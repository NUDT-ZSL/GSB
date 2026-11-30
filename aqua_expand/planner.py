from __future__ import annotations

import copy
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from .codec import identifier_sort_key, pad_to, sha256_hex, stable_json, xor_bytes
from .errors import InputError
from .model import (
    InputSet,
    Snapshot,
    SourceBlock,
    TargetBlock,
    TargetLayout,
    TargetStripe,
)


@dataclass
class ExpansionAnalysis:
    inputs: InputSet
    target_layout: TargetLayout
    affected_stripes: list[dict[str, Any]]
    stripe_mappings: list[dict[str, Any]]
    batch_plan: dict[str, Any]
    hash_report: dict[str, Any]
    snapshot_protection: dict[str, Any]
    capacity_ledger: dict[str, Any]
    recovery_results: dict[str, Any]
    anomalies: list[dict[str, Any]]
    write_outcomes: list[dict[str, Any]]
    parity_summaries: list[dict[str, Any]]
    source_by_id: dict[str, SourceBlock] = field(default_factory=dict)
    target_by_source_id: dict[str, TargetBlock] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "volume_id": self.inputs.layout.volume_id,
            "source_layout_version": self.inputs.layout.layout_version,
            "target_layout_version": self.target_layout.layout_version,
            "affected_stripe_count": len(self.affected_stripes),
            "batch_count": len(self.batch_plan["batches"]),
            "hash_summary": self.hash_report["summary"],
            "recoverable_stripe_count": len(
                self.recovery_results["recoverable_stripes"]
            ),
            "unrecoverable_stripe_count": len(
                self.recovery_results["unrecoverable_stripes"]
            ),
            "capacity_ledger": self.capacity_ledger,
        }


class ExpansionPlanner:
    def __init__(
        self,
        inputs: InputSet,
        *,
        max_stripes_per_batch: int = 2,
        max_bytes_per_batch: int = 1 << 20,
        repair_recoverable: bool = True,
    ) -> None:
        if max_stripes_per_batch <= 0:
            raise InputError("max_stripes_per_batch must be positive")
        if max_bytes_per_batch <= 0:
            raise InputError("max_bytes_per_batch must be positive")
        self.inputs = inputs
        self.layout = inputs.layout
        self.max_stripes_per_batch = max_stripes_per_batch
        self.max_bytes_per_batch = max_bytes_per_batch
        self.repair_recoverable = repair_recoverable
        self.anomalies: list[dict[str, Any]] = []
        self.source_by_id: dict[str, SourceBlock] = {
            block.block_id: block for block in self.layout.all_blocks()
        }
        self.touched_source_ids: set[str] = set()
        self._write_block_hits: dict[str, list[SourceBlock]] = {}
        self.affected_ids: set[int | str] = set()
        self.target_by_source_id: dict[str, TargetBlock] = {}
        self.target_by_id: dict[str, TargetBlock] = {}
        self.stripe_mappings: list[dict[str, Any]] = []
        self.parity_summaries: list[dict[str, Any]] = []

    def build(self) -> ExpansionAnalysis:
        self._validate_input()
        self._apply_source_faults()
        self._mark_snapshot_blocks()
        self._apply_active_writes()
        self._recover_source_blocks()
        target = self._build_target_layout()
        self._apply_target_faults(target)
        affected = self._affected_report()
        plan = self._build_batch_plan(affected)
        recovery = self._validate_and_recover(target)
        hash_report = self._build_hash_report(target)
        protection = self._build_snapshot_protection(target)
        write_outcomes = self._build_write_outcomes(target)
        ledger = self._build_capacity_ledger(
            target, affected, plan, recovery, protection
        )
        anomalies = self._collect_anomalies(target, recovery, protection, plan)
        return ExpansionAnalysis(
            inputs=self.inputs,
            target_layout=target,
            affected_stripes=affected,
            stripe_mappings=self.stripe_mappings,
            batch_plan=plan,
            hash_report=hash_report,
            snapshot_protection=protection,
            capacity_ledger=ledger,
            recovery_results=recovery,
            anomalies=anomalies,
            write_outcomes=write_outcomes,
            parity_summaries=self.parity_summaries,
            source_by_id=self.source_by_id,
            target_by_source_id=self.target_by_source_id,
        )

    def adopt_batch_plan(
        self, plan: dict[str, Any], analysis: ExpansionAnalysis
    ) -> None:
        """Use a persisted plan when a run is resumed with different CLI limits."""
        self._current_batch_plan = copy.deepcopy(plan)
        analysis.batch_plan = copy.deepcopy(plan)
        analysis.write_outcomes = self._build_write_outcomes(analysis.target_layout)
        analysis.capacity_ledger["batch_plan_migration_total_bytes"] = sum(
            int(batch["total_bytes"]) for batch in plan["batches"]
        )
        analysis.capacity_ledger["migration_total_matches_batch_plan"] = (
            analysis.capacity_ledger["migration_total_bytes"]
            == analysis.capacity_ledger["batch_plan_migration_total_bytes"]
        )
        analysis.capacity_ledger["batch_plan_migration_data_total_bytes"] = sum(
            int(batch["data_bytes"]) for batch in plan["batches"]
        )
        analysis.capacity_ledger["migration_data_total_matches_batch_plan"] = (
            analysis.capacity_ledger["migration_data_total_bytes"]
            == analysis.capacity_ledger["batch_plan_migration_data_total_bytes"]
        )

    def _validate_input(self) -> None:
        if self.layout.disk_count < 2:
            raise InputError("source layout must have at least two disks")
        if self.layout.added_disks < 1:
            raise InputError("at least one disk must be added")
        seen: set[str] = set()
        for block in self.layout.all_blocks():
            if block.block_id in seen:
                raise InputError(f"duplicate physical block_id: {block.block_id!r}")
            seen.add(block.block_id)
        offsets: dict[int, str] = {}
        for stripe in self.layout.stripes:
            for block in stripe.data_blocks:
                if block.logical_offset in offsets:
                    self.anomalies.append(
                        {
                            "stripe_id": stripe.stripe_id,
                            "block_id": block.block_id,
                            "reason": "overlapping_logical_offset",
                            "detail": (
                                f"offset {block.logical_offset} also used by "
                                f"{offsets[block.logical_offset]}"
                            ),
                        }
                    )
                offsets[block.logical_offset] = block.block_id

    def _apply_source_faults(self) -> None:
        faults = self.layout.metadata.get("faults") or []
        if isinstance(faults, dict):
            faults = [faults]
        if not isinstance(faults, list):
            return
        for fault in faults:
            if not isinstance(fault, dict):
                continue
            target_stripe = fault.get("target_stripe_id", fault.get("new_stripe_id"))
            target_role = fault.get("target_role", fault.get("role"))
            if target_stripe is not None or (
                target_role is not None and fault.get("target") is True
            ):
                continue
            block_id = fault.get("block_id", fault.get("source_block_id"))
            if block_id is None:
                continue
            block = self.source_by_id.get(str(block_id))
            if block is None:
                self.anomalies.append(
                    {
                        "stripe_id": fault.get("stripe_id"),
                        "block_id": str(block_id),
                        "reason": "fault_reference_missing",
                        "detail": "source fault refers to an unknown block",
                    }
                )
                continue
            hex_value = fault.get("stored_hex", fault.get("faulty_hex"))
            if hex_value is None:
                continue
            try:
                faulty = bytes.fromhex("".join(str(hex_value).split()))
            except ValueError:
                self.anomalies.append(
                    {
                        "stripe_id": block.stripe_id,
                        "block_id": block.block_id,
                        "reason": "invalid_fault_payload",
                        "detail": "stored_hex is not valid hexadecimal",
                    }
                )
                continue
            block.stored_original = pad_to(faulty, block.length)
            block.stored_active = block.stored_original

    def _mark_snapshot_blocks(self) -> None:
        for stripe in self.layout.stripes:
            for block in stripe.data_blocks:
                end = block.logical_offset + block.length
                for snapshot in self.inputs.snapshots:
                    if snapshot.read_only and snapshot.overlaps(
                        block.logical_offset, end
                    ):
                        block.snapshot_ids.add(snapshot.snapshot_id)

    def _apply_active_writes(self) -> None:
        for write in self.inputs.writes:
            hits: list[SourceBlock] = []
            write_end = write.end
            content_missing = bool(write.metadata.get("content_missing"))
            for stripe in self.layout.stripes:
                for block in stripe.data_blocks:
                    block_start = block.logical_offset
                    block_end = block_start + block.length
                    overlap_start = max(write.logical_offset, block_start)
                    overlap_end = min(write_end, block_end)
                    if overlap_end <= overlap_start:
                        continue
                    if not content_missing:
                        source_slice = slice(
                            overlap_start - write.logical_offset,
                            overlap_end - write.logical_offset,
                        )
                        block_slice = slice(
                            overlap_start - block_start,
                            overlap_end - block_start,
                        )
                        stored = bytearray(block.stored_active or b"")
                        canonical = bytearray(block.canonical_active or b"")
                        replacement = write.content[source_slice]
                        stored[block_slice] = replacement
                        canonical[block_slice] = replacement
                        block.stored_active = bytes(stored)
                        block.canonical_active = bytes(canonical)
                        if block.snapshot_ids:
                            block.copy_on_write = True
                    hits.append(block)
                    if not content_missing:
                        self.touched_source_ids.add(block.block_id)
            self._write_block_hits[write.write_id] = hits
            if content_missing:
                self.anomalies.append(
                    {
                        "stripe_id": (
                            sorted(
                                {block.stripe_id for block in hits},
                                key=identifier_sort_key,
                            )[0]
                            if hits
                            else None
                        ),
                        "block_id": None,
                        "reason": "position_only_write_not_applied",
                        "detail": (
                            f"write {write.write_id} has no content; its position "
                            "was recorded but no block bytes were changed"
                        ),
                    }
                )
            if not hits and write.length > 0:
                first_candidates = [
                    block
                    for stripe in self.layout.stripes
                    for block in stripe.data_blocks
                ]
                if first_candidates:
                    self.anomalies.append(
                        {
                            "stripe_id": None,
                            "block_id": None,
                            "reason": "write_outside_data_blocks",
                            "detail": (
                                f"write {write.write_id} at "
                                f"[{write.logical_offset},{write_end}) "
                                "does not intersect any source data block"
                            ),
                        }
                    )
            if write.length == 0:
                self.anomalies.append(
                    {
                        "stripe_id": None,
                        "block_id": None,
                        "reason": "empty_write",
                        "detail": f"write {write.write_id} has zero length",
                    }
                )

    def _recover_source_blocks(self) -> None:
        for stripe in self.layout.stripes:
            missing_data = [
                block for block in stripe.data_blocks if block.missing
            ]
            parity_missing = (
                stripe.parity_block is not None
                and stripe.parity_block.missing
            )
            if (
                len(missing_data) == 1
                and not parity_missing
                and missing_data[0].block_id not in self.touched_source_ids
            ):
                bad = missing_data[0]
                parity = stripe.parity_block
                other_data = [
                    pad_to(block.stored_active or b"", bad.length)
                    for block in stripe.data_blocks
                    if block.block_id != bad.block_id
                ]
                reconstructed = xor_bytes(
                    [
                        *other_data,
                        pad_to(parity.stored_active or b"", bad.length),
                    ],
                    bad.length,
                )
                bad.stored_active = reconstructed
                if not bad.metadata.get("canonical_content_present"):
                    bad.canonical_active = reconstructed
                    bad.canonical_original = reconstructed
                bad.metadata["source_recovered"] = True
            elif (
                len(missing_data) == 0
                and parity_missing
                and stripe.parity_block is not None
            ):
                parity = stripe.parity_block
                reconstructed = xor_bytes(
                    (
                        pad_to(block.stored_active or b"", parity.length)
                        for block in stripe.data_blocks
                    ),
                    parity.length,
                )
                parity.stored_active = reconstructed
                if not parity.metadata.get("canonical_content_present"):
                    parity.canonical_active = reconstructed
                    parity.canonical_original = reconstructed
                parity.metadata["source_recovered"] = True

    def _build_target_layout(self) -> TargetLayout:
        new_disk_count = self.layout.target_disk_count
        data_width = new_disk_count - 1
        if data_width < 1:
            raise InputError("target layout must have at least one data disk")
        candidate_stripes: list[dict[str, Any]] = []
        ordered_sources = sorted(
            self.layout.stripes, key=lambda stripe: identifier_sort_key(stripe.stripe_id)
        )
        for stripe_index, source_stripe in enumerate(ordered_sources):
            group = [
                (source_stripe, block)
                for block in sorted(
                    source_stripe.data_blocks,
                    key=lambda block: (block.position, block.block_id),
                )
            ]
            if len(group) > data_width:
                raise InputError(
                    f"target data width {data_width} cannot hold "
                    f"{len(group)} blocks from stripe {source_stripe.stripe_id!r}"
                )
            parity_disk = (new_disk_count - 1 - stripe_index % new_disk_count) % new_disk_count
            data_disks = [
                (parity_disk + 1 + position) % new_disk_count
                for position in range(data_width)
            ]
            candidate_stripes.append(
                {
                    "stripe_index": stripe_index,
                    "group": group,
                    "parity_disk": parity_disk,
                    "data_disks": data_disks,
                }
            )

        source_to_target: dict[int | str, list[dict[str, Any]]] = defaultdict(list)
        for candidate in candidate_stripes:
            for position, (source_stripe, source_block) in enumerate(
                candidate["group"]
            ):
                source_to_target[source_stripe.stripe_id].append(
                    {
                        "candidate": candidate,
                        "position": position,
                        "disk_id": candidate["data_disks"][position],
                        "source_stripe": source_stripe,
                        "source_block": source_block,
                    }
                )

        old_parity_disk = {
            stripe.stripe_id: (
                stripe.parity_block.disk_id
                if stripe.parity_block is not None
                else None
            )
            for stripe in self.layout.stripes
        }
        new_width = data_width + 1

        for stripe in self.layout.stripes:
            targets = source_to_target.get(stripe.stripe_id, [])
            reasons: list[str] = []
            if stripe.width != new_width:
                reasons.append("width_change")
            if any(
                target["position"] != target["source_block"].position
                or target["disk_id"] != target["source_block"].disk_id
                for target in targets
            ):
                reasons.append("position_reorder")
            target_stripe_ids = {
                target["candidate"]["stripe_index"] for target in targets
            }
            if any(
                old_parity_disk.get(stripe.stripe_id)
                != candidate_stripes[target_stripe_id]["parity_disk"]
                for target_stripe_id in target_stripe_ids
            ):
                reasons.append("parity_disk_change")
            if reasons:
                self.affected_ids.add(stripe.stripe_id)

        target_stripes: list[TargetStripe] = []
        version = self.layout.target_layout_version
        for candidate in candidate_stripes:
            stripe_index = candidate["stripe_index"]
            source_ids = {
                source_stripe.stripe_id
                for source_stripe, _ in candidate["group"]
            }
            data_targets: list[TargetBlock] = []
            for position, (source_stripe, source_block) in enumerate(
                candidate["group"]
            ):
                affected = source_stripe.stripe_id in self.affected_ids
                cow_for_snapshot = bool(source_block.snapshot_ids) and (
                    affected or source_block.copy_on_write
                )
                if affected:
                    block_id = f"new-v{version}-s{stripe_index}-d{position}"
                elif source_block.copy_on_write:
                    block_id = (
                        f"new-v{version}-s{stripe_index}-d{position}"
                        f"-cow-{source_block.block_id}"
                    )
                else:
                    block_id = source_block.block_id
                segment = TargetBlock(
                    block_id=block_id,
                    stripe_id=stripe_index,
                    role="data",
                    position=position,
                    disk_id=candidate["data_disks"][position],
                    logical_offset=source_block.logical_offset,
                    length=source_block.length,
                    canonical=source_block.canonical_active or b"",
                    stored=source_block.stored_active or b"",
                    source_block_id=source_block.block_id,
                    source_stripe_id=source_stripe.stripe_id,
                    snapshot_ids=set(source_block.snapshot_ids),
                    copy_on_write=cow_for_snapshot,
                    missing=source_block.missing,
                )
                data_targets.append(segment)
                self.target_by_source_id[source_block.block_id] = segment
                self.target_by_id[block_id] = segment

            parity_offset = min(
                (block.logical_offset for block in data_targets),
                default=0,
            )
            parity_bytes = self._stripe_parity(data_targets)
            preserve_parity = self._can_preserve_parity(candidate, data_targets)
            if preserve_parity:
                source_ids_in_group = list(source_ids)
                source_stripe = next(
                    stripe
                    for stripe in self.layout.stripes
                    if stripe.stripe_id == source_ids_in_group[0]
                )
                old_parity = source_stripe.parity_block
                if old_parity is None:
                    preserve_parity = False
            if preserve_parity:
                parity_segment = TargetBlock(
                    block_id=old_parity.block_id,
                    stripe_id=stripe_index,
                    role="parity",
                    position=data_width,
                    disk_id=candidate["parity_disk"],
                    logical_offset=parity_offset,
                    length=self.layout.chunk_size,
                    canonical=parity_bytes,
                    stored=old_parity.stored_active or b"",
                    source_block_id=old_parity.block_id,
                    source_stripe_id=source_stripe.stripe_id,
                    parity_recomputed=False,
                )
            else:
                source_parity = self._source_parity_for_group(source_ids)
                parity_segment = TargetBlock(
                    block_id=f"new-v{version}-s{stripe_index}-p",
                    stripe_id=stripe_index,
                    role="parity",
                    position=data_width,
                    disk_id=candidate["parity_disk"],
                    logical_offset=parity_offset,
                    length=self.layout.chunk_size,
                    canonical=parity_bytes,
                    stored=parity_bytes,
                    source_block_id=(
                        source_parity.block_id if source_parity is not None else None
                    ),
                    source_stripe_id=(
                        source_parity.stripe_id if source_parity is not None else None
                    ),
                    parity_recomputed=True,
                )
            self.target_by_id[parity_segment.block_id] = parity_segment
            disk_ids = list(candidate["data_disks"]) + [candidate["parity_disk"]]
            target_stripes.append(
                TargetStripe(
                    stripe_id=stripe_index,
                    data_blocks=data_targets,
                    parity_block=parity_segment,
                    disk_ids=disk_ids,
                    source_stripe_ids=source_ids,
                )
            )
        target = TargetLayout(
            volume_id=self.layout.volume_id,
            source_layout_version=self.layout.layout_version,
            layout_version=version,
            disk_count=new_disk_count,
            data_width=data_width,
            chunk_size=self.layout.chunk_size,
            stripes=target_stripes,
        )
        self._build_stripe_mappings(target, source_to_target, candidate_stripes)
        return target

    def _stripe_parity(self, data_blocks: Iterable[TargetBlock]) -> bytes:
        return xor_bytes(
            (pad_to(block.canonical, self.layout.chunk_size) for block in data_blocks),
            self.layout.chunk_size,
        )

    def _can_preserve_parity(
        self,
        candidate: dict[str, Any],
        data_targets: list[TargetBlock],
    ) -> bool:
        source_ids = {
            source_stripe.stripe_id for source_stripe, _ in candidate["group"]
        }
        if len(source_ids) != 1:
            return False
        source_id = next(iter(source_ids))
        if source_id in self.affected_ids:
            return False
        if any(
            block.source_block_id in self.touched_source_ids
            for block in data_targets
        ):
            return False
        source_stripe = next(
            stripe for stripe in self.layout.stripes if stripe.stripe_id == source_id
        )
        old_parity = source_stripe.parity_block
        if old_parity is None or old_parity.missing:
            return False
        computed = self._stripe_parity(data_targets)
        return (
            (old_parity.canonical_active or b"") == computed
            and (old_parity.stored_active or b"") == computed
        )

    def _source_parity_for_group(
        self, source_ids: set[int | str]
    ) -> SourceBlock | None:
        ordered = sorted(source_ids, key=identifier_sort_key)
        for source_id in ordered:
            stripe = next(
                (
                    item
                    for item in self.layout.stripes
                    if item.stripe_id == source_id
                ),
                None,
            )
            if stripe is not None and stripe.parity_block is not None:
                return stripe.parity_block
        return None

    def _build_stripe_mappings(
        self,
        target: TargetLayout,
        source_to_target: dict[int | str, list[dict[str, Any]]],
        candidates: list[dict[str, Any]],
    ) -> None:
        target_by_source: dict[str, TargetBlock] = self.target_by_source_id
        for source_stripe in sorted(
            self.layout.stripes, key=lambda item: identifier_sort_key(item.stripe_id)
        ):
            targets = source_to_target.get(source_stripe.stripe_id, [])
            reasons: list[str] = []
            if source_stripe.width != target.width:
                reasons.append("width_change")
            if any(
                target_info["position"] != target_info["source_block"].position
                or target_info["disk_id"] != target_info["source_block"].disk_id
                for target_info in targets
            ):
                reasons.append("position_reorder")
            target_stripe_ids = sorted(
                {target_info["candidate"]["stripe_index"] for target_info in targets}
            )
            if any(
                source_stripe.parity_block is not None
                and source_stripe.parity_block.disk_id
                != candidates[target_stripe_id]["parity_disk"]
                for target_stripe_id in target_stripe_ids
            ):
                reasons.append("parity_disk_change")
            blocks: list[dict[str, Any]] = []
            for target_info in sorted(
                targets, key=lambda item: item["position"]
            ):
                source_block = target_info["source_block"]
                target_block = target_by_source.get(source_block.block_id)
                if target_block is None:
                    continue
                blocks.append(
                    {
                        "old_block_id": source_block.block_id,
                        "new_block_id": target_block.block_id,
                        "role": "data",
                        "old_position": source_block.position,
                        "new_position": target_block.position,
                        "old_disk_id": source_block.disk_id,
                        "new_disk_id": target_block.disk_id,
                        "logical_offset": source_block.logical_offset,
                        "length": source_block.length,
                        "snapshot_ids": sorted(source_block.snapshot_ids),
                        "copy_on_write": target_block.copy_on_write,
                    }
                )
            parity_targets: list[dict[str, Any]] = []
            for target_stripe_id in target_stripe_ids:
                target_stripe = target.stripes[target_stripe_id]
                parity_targets.append(
                    {
                        "new_stripe_id": target_stripe.stripe_id,
                        "old_parity_block_id": (
                            source_stripe.parity_block.block_id
                            if source_stripe.parity_block is not None
                            else None
                        ),
                        "new_parity_block_id": (
                            target_stripe.parity_block.block_id
                            if target_stripe.parity_block is not None
                            else None
                        ),
                        "old_parity_disk_id": (
                            source_stripe.parity_block.disk_id
                            if source_stripe.parity_block is not None
                            else None
                        ),
                        "new_parity_disk_id": (
                            target_stripe.parity_block.disk_id
                            if target_stripe.parity_block is not None
                            else None
                        ),
                        "parity_recomputed": (
                            target_stripe.parity_block.parity_recomputed
                            if target_stripe.parity_block is not None
                            else False
                        ),
                    }
                )
            self.stripe_mappings.append(
                {
                    "old_stripe_id": source_stripe.stripe_id,
                    "new_stripe_ids": target_stripe_ids,
                    "affected": source_stripe.stripe_id in self.affected_ids,
                    "reasons": reasons,
                    "old_width": source_stripe.width,
                    "new_width": target.width,
                    "old_data_blocks": [
                        block.block_id for block in source_stripe.data_blocks
                    ],
                    "old_parity_block": (
                        source_stripe.parity_block.block_id
                        if source_stripe.parity_block is not None
                        else None
                    ),
                    "data_block_mappings": blocks,
                    "parity_mappings": parity_targets,
                }
            )
            if source_stripe.stripe_id in self.affected_ids:
                old_parity_hash = (
                    source_stripe.parity_block.original_hash
                    if source_stripe.parity_block is not None
                    else None
                )
                for parity_mapping in parity_targets:
                    target_stripe = target.stripes[parity_mapping["new_stripe_id"]]
                    parity = target_stripe.parity_block
                    self.parity_summaries.append(
                        {
                            "old_stripe_id": source_stripe.stripe_id,
                            "new_stripe_id": target_stripe.stripe_id,
                            "old_parity_block_id": parity_mapping[
                                "old_parity_block_id"
                            ],
                            "new_parity_block_id": parity_mapping[
                                "new_parity_block_id"
                            ],
                            "old_parity_disk_id": parity_mapping[
                                "old_parity_disk_id"
                            ],
                            "new_parity_disk_id": parity_mapping[
                                "new_parity_disk_id"
                            ],
                            "before_hash": old_parity_hash,
                            "after_hash": parity.hash if parity is not None else None,
                            "changed": (
                                old_parity_hash != parity.hash
                                if parity is not None
                                else True
                            ),
                            "recomputed": (
                                parity.parity_recomputed
                                if parity is not None
                                else False
                            ),
                        }
                    )

    def _apply_target_faults(self, target: TargetLayout) -> None:
        faults = self.layout.metadata.get("faults") or []
        if isinstance(faults, dict):
            faults = [faults]
        if not isinstance(faults, list):
            return
        for fault in faults:
            if not isinstance(fault, dict):
                continue
            target_flag = bool(fault.get("target"))
            block_id = fault.get("target_block_id", fault.get("new_block_id"))
            stripe_id = fault.get("target_stripe_id", fault.get("new_stripe_id"))
            role = fault.get("target_role", fault.get("role"))
            if not target_flag and block_id is None and stripe_id is None:
                continue
            target_block: TargetBlock | None = None
            if block_id is not None:
                target_block = self.target_by_id.get(str(block_id))
            elif stripe_id is not None:
                try:
                    stripe = target.stripes[int(stripe_id)]
                except (ValueError, IndexError):
                    stripe = None
                if stripe is not None:
                    if role == "parity":
                        target_block = stripe.parity_block
                    else:
                        position = int(fault.get("position", 0))
                        if 0 <= position < len(stripe.data_blocks):
                            target_block = stripe.data_blocks[position]
            if target_block is None:
                continue
            hex_value = fault.get("stored_hex", fault.get("faulty_hex"))
            if hex_value is None:
                continue
            try:
                faulty = bytes.fromhex("".join(str(hex_value).split()))
            except ValueError:
                continue
            target_block.stored = pad_to(faulty, target_block.length)

    def _affected_report(self) -> list[dict[str, Any]]:
        affected: list[dict[str, Any]] = []
        for mapping in self.stripe_mappings:
            if not mapping["affected"]:
                continue
            source_stripe = next(
                stripe
                for stripe in self.layout.stripes
                if stripe.stripe_id == mapping["old_stripe_id"]
            )
            affected.append(
                {
                    "stripe_id": source_stripe.stripe_id,
                    "reasons": list(mapping["reasons"]),
                    "old_width": source_stripe.width,
                    "new_width": mapping["new_width"],
                    "old_data_block_ids": [
                        block.block_id for block in source_stripe.data_blocks
                    ],
                    "old_parity_block_id": (
                        source_stripe.parity_block.block_id
                        if source_stripe.parity_block is not None
                        else None
                    ),
                    "new_stripe_ids": list(mapping["new_stripe_ids"]),
                    "new_data_block_ids": [
                        item["new_block_id"]
                        for item in mapping["data_block_mappings"]
                    ],
                    "new_parity_block_ids": [
                        item["new_parity_block_id"]
                        for item in mapping["parity_mappings"]
                    ],
                    "migration_bytes": sum(
                        block.length for block in source_stripe.all_blocks()
                    ),
                }
            )
        return affected

    def _build_batch_plan(
        self, affected: list[dict[str, Any]]
    ) -> dict[str, Any]:
        batches: list[dict[str, Any]] = []
        current: list[dict[str, Any]] = []
        current_bytes = 0
        current_data_bytes = 0
        current_parity_count = 0
        start_index = 0

        def flush(end_index: int) -> None:
            nonlocal current, current_bytes, current_data_bytes
            nonlocal current_parity_count, start_index
            if not current:
                return
            batch_no = len(batches)
            source_ids = [item["stripe_id"] for item in current]
            target_data_ids: list[str] = []
            target_parity_ids: list[str] = []
            for item in current:
                target_data_ids.extend(item["new_data_block_ids"])
                target_parity_ids.extend(
                    block_id
                    for block_id in item["new_parity_block_ids"]
                    if block_id is not None
                )
            batches.append(
                {
                    "batch_no": batch_no,
                    "start_stripe_index": start_index,
                    "end_stripe_index": end_index,
                    "stripe_ids": source_ids,
                    "old_stripe_ids": source_ids,
                    "total_bytes": current_bytes,
                    "data_bytes": current_data_bytes,
                    "parity_bytes": current_bytes - current_data_bytes,
                    "data_block_ids": target_data_ids,
                    "parity_block_ids": target_parity_ids,
                    "parity_recomputed_count": current_parity_count,
                    "completed_data_blocks": target_data_ids,
                    "parity_recomputed": current_parity_count > 0,
                    "next_stripe_index": end_index,
                    "next_batch_no": batch_no + 1,
                }
            )
            start_index = end_index
            current = []
            current_bytes = 0
            current_data_bytes = 0
            current_parity_count = 0

        for index, item in enumerate(affected):
            source_stripe = next(
                stripe
                for stripe in self.layout.stripes
                if stripe.stripe_id == item["stripe_id"]
            )
            data_bytes = sum(
                block.length for block in source_stripe.data_blocks
            )
            total_bytes = item["migration_bytes"]
            if total_bytes > self.max_bytes_per_batch:
                self.anomalies.append(
                    {
                        "stripe_id": item["stripe_id"],
                        "block_id": None,
                        "reason": "stripe_exceeds_batch_byte_limit",
                        "detail": (
                            f"stripe needs {total_bytes} bytes but batch limit is "
                            f"{self.max_bytes_per_batch}; it is isolated in one batch"
                        ),
                    }
                )
            would_exceed = (
                current
                and current_bytes + total_bytes > self.max_bytes_per_batch
            )
            would_exceed_count = (
                current and len(current) >= self.max_stripes_per_batch
            )
            if would_exceed or would_exceed_count:
                flush(index)
            current.append(item)
            current_bytes += total_bytes
            current_data_bytes += data_bytes
            current_parity_count += sum(
                1
                for parity in self._parities_for_old_stripe(item["stripe_id"])
                if parity
            )
        flush(len(affected))

        total_bytes = sum(batch["total_bytes"] for batch in batches)
        data_bytes = sum(batch["data_bytes"] for batch in batches)
        affected_data_total = sum(
            block.length
            for stripe in self.layout.stripes
            if stripe.stripe_id in self.affected_ids
            for block in stripe.data_blocks
        )
        plan = {
            "volume_id": self.layout.volume_id,
            "source_layout_version": self.layout.layout_version,
            "target_layout_version": self.layout.target_layout_version,
            "max_stripes_per_batch": self.max_stripes_per_batch,
            "max_bytes_per_batch": self.max_bytes_per_batch,
            "affected_stripe_ids": [item["stripe_id"] for item in affected],
            "batches": batches,
            "summary": {
                "batch_count": len(batches),
                "affected_stripe_count": len(affected),
                "migration_total_bytes": total_bytes,
                "migration_block_total_bytes": total_bytes,
                "migration_data_bytes": data_bytes,
                "migration_data_total_bytes": data_bytes,
                "migration_parity_bytes": total_bytes - data_bytes,
                "affected_data_total_bytes": affected_data_total,
            },
        }
        self._current_batch_plan = plan
        return plan

    def _parities_for_old_stripe(
        self, stripe_id: int | str
    ) -> list[TargetBlock]:
        result: list[TargetBlock] = []
        for mapping in self.stripe_mappings:
            if mapping["old_stripe_id"] != stripe_id:
                continue
            for item in mapping["parity_mappings"]:
                new_id = item["new_parity_block_id"]
                if new_id in self.target_by_id:
                    result.append(self.target_by_id[new_id])
        return result

    def _batch_for_source(self, stripe_id: int | str) -> int | None:
        for batch in self._current_batch_plan["batches"]:
            if stripe_id in batch["old_stripe_ids"]:
                return int(batch["batch_no"])
        return None

    def _validate_and_recover(self, target: TargetLayout) -> dict[str, Any]:
        stripe_results: list[dict[str, Any]] = []
        recoverable: list[dict[str, Any]] = []
        unrecoverable: list[dict[str, Any]] = []
        inconsistent: list[int | str] = []
        for stripe in target.stripes:
            blocks = stripe.all_blocks()
            bad: list[tuple[TargetBlock, str]] = []
            for block in blocks:
                if block.missing:
                    bad.append((block, "missing"))
                    block.initial_status = "missing"
                elif block.stored != block.canonical:
                    bad.append((block, "inconsistent"))
                    block.initial_status = "inconsistent"
                else:
                    block.initial_status = "consistent"
            if not bad:
                stripe_results.append(
                    {
                        "new_stripe_id": stripe.stripe_id,
                        "source_stripe_ids": sorted(
                            stripe.source_stripe_ids, key=identifier_sort_key
                        ),
                        "status": "consistent",
                        "bad_blocks": [],
                        "recovered_blocks": [],
                    }
                )
                continue

            inconsistent.append(stripe.stripe_id)
            if len(bad) == 1:
                bad_block, initial_status = bad[0]
                reconstructed = self._reconstruct_block(stripe, bad_block)
                expected = pad_to(bad_block.canonical, bad_block.length)
                if reconstructed is not None and reconstructed == expected:
                    bad_block.recovery_status = "recovered"
                    if self.repair_recoverable:
                        bad_block.stored = reconstructed
                        bad_block.missing = False
                    source_block = (
                        self.source_by_id.get(bad_block.source_block_id or "")
                        if bad_block.source_block_id is not None
                        else None
                    )
                    result = {
                        "new_stripe_id": stripe.stripe_id,
                        "source_stripe_ids": sorted(
                            stripe.source_stripe_ids, key=identifier_sort_key
                        ),
                        "status": "recoverable",
                        "bad_block_id": bad_block.block_id,
                        "bad_block_role": bad_block.role,
                        "initial_status": initial_status,
                        "source_block_id": bad_block.source_block_id,
                        "source_original_hash": (
                            source_block.original_hash if source_block else None
                        ),
                        "expected_hash": bad_block.expected_hash,
                        "recovered_hash": sha256_hex(reconstructed),
                        "matches_old_original": reconstructed == expected,
                        "repair_applied": self.repair_recoverable,
                        "recovered_blocks": [
                            {
                                "block_id": bad_block.block_id,
                                "role": bad_block.role,
                                "hash": sha256_hex(reconstructed),
                                "matches_old_original": True,
                            }
                        ],
                    }
                    recoverable.append(result)
                    stripe_results.append(result)
                else:
                    bad_block.recovery_status = "unrecoverable"
                    result = {
                        "new_stripe_id": stripe.stripe_id,
                        "source_stripe_ids": sorted(
                            stripe.source_stripe_ids, key=identifier_sort_key
                        ),
                        "status": "unrecoverable",
                        "bad_blocks": [
                            {
                                "block_id": block.block_id,
                                "role": block.role,
                                "status": initial_status,
                                "expected_hash": block.expected_hash,
                            }
                        ],
                        "recovered_blocks": [],
                    }
                    unrecoverable.append(result)
                    stripe_results.append(result)
            else:
                for block, _ in bad:
                    block.recovery_status = "unrecoverable"
                result = {
                    "new_stripe_id": stripe.stripe_id,
                    "source_stripe_ids": sorted(
                        stripe.source_stripe_ids, key=identifier_sort_key
                    ),
                    "status": "unrecoverable",
                    "bad_blocks": [
                        {
                            "block_id": block.block_id,
                            "role": block.role,
                            "status": initial_status,
                            "expected_hash": block.expected_hash,
                        }
                        for block, initial_status in bad
                    ],
                    "recovered_blocks": [],
                }
                unrecoverable.append(result)
                stripe_results.append(result)

        return {
            "inconsistent_stripe_ids": inconsistent,
            "recoverable_stripes": recoverable,
            "unrecoverable_stripes": unrecoverable,
            "stripes": stripe_results,
            "repair_recoverable": self.repair_recoverable,
        }

    def _reconstruct_block(
        self, stripe: TargetStripe, bad_block: TargetBlock
    ) -> bytes | None:
        if bad_block.role == "parity":
            return xor_bytes(
                (
                    pad_to(block.stored, bad_block.length)
                    for block in stripe.data_blocks
                ),
                bad_block.length,
            )
        parity = stripe.parity_block
        if parity is None:
            return None
        other_data = [
            pad_to(block.stored, bad_block.length)
            for block in stripe.data_blocks
            if block.block_id != bad_block.block_id
        ]
        return xor_bytes(
            [*other_data, pad_to(parity.stored, bad_block.length)],
            bad_block.length,
        )

    def _build_hash_report(self, target: TargetLayout) -> dict[str, Any]:
        entries: list[dict[str, Any]] = []
        for mapping in self.stripe_mappings:
            for item in mapping["data_block_mappings"]:
                target_block = self.target_by_id.get(item["new_block_id"])
                if target_block is None:
                    continue
                source = self.source_by_id.get(item["old_block_id"])
                entries.append(
                    self._hash_entry(
                        target_block,
                        source=source,
                        phase="active",
                        before_hash=(
                            source.original_hash if source is not None else None
                        ),
                    )
                )
            for parity_mapping in mapping["parity_mappings"]:
                new_id = parity_mapping["new_parity_block_id"]
                target_block = self.target_by_id.get(str(new_id))
                if target_block is None:
                    continue
                source = self.source_by_id.get(
                    str(parity_mapping["old_parity_block_id"])
                )
                entries.append(
                    self._hash_entry(
                        target_block,
                        source=source,
                        phase="active",
                        before_hash=(
                            source.original_hash if source is not None else None
                        ),
                    )
                )

        active_ids = {
            entry["block_id"] for entry in entries if entry["phase"] == "active"
        }
        for source in self.source_by_id.values():
            if source.role != "data" or not source.snapshot_ids:
                continue
            if source.block_id in active_ids:
                continue
            target_block = self.target_by_source_id.get(source.block_id)
            entries.append(
                {
                    "phase": "retained",
                    "block_id": source.block_id,
                    "target_block_id": (
                        target_block.block_id if target_block is not None else None
                    ),
                    "source_block_id": source.block_id,
                    "stripe_id": source.stripe_id,
                    "target_stripe_id": (
                        target_block.stripe_id if target_block is not None else None
                    ),
                    "role": "data",
                    "disk_id": source.disk_id,
                    "logical_offset": source.logical_offset,
                    "length": source.length,
                    "before_hash": source.original_hash,
                    "after_hash": source.original_hash,
                    "expected_hash": sha256_hex(source.canonical_original),
                    "status": "snapshot_only",
                    "initial_status": "snapshot_only",
                    "final_status": "snapshot_only",
                    "recovery_status": "not_needed",
                    "snapshot_ids": sorted(source.snapshot_ids),
                    "copy_on_write": True,
                }
            )

        entries.sort(
            key=lambda entry: (
                identifier_sort_key(entry.get("target_stripe_id") or entry.get("stripe_id") or 0),
                0 if entry["role"] == "data" else 1,
                entry.get("logical_offset", 0),
                entry["block_id"],
                entry["phase"],
            )
        )
        counts = {
            "consistent": 0,
            "inconsistent": 0,
            "missing": 0,
            "snapshot_only": 0,
        }
        final_counts = {
            "consistent": 0,
            "inconsistent": 0,
            "missing": 0,
            "snapshot_only": 0,
        }
        for entry in entries:
            counts[entry["status"]] = counts.get(entry["status"], 0) + 1
            final_status = entry.get("final_status", entry["status"])
            final_counts[final_status] = final_counts.get(final_status, 0) + 1
        inconsistent_stripes = sorted(
            {
                entry.get("target_stripe_id")
                for entry in entries
                if entry["status"] in ("inconsistent", "missing")
                and entry.get("target_stripe_id") is not None
            },
            key=identifier_sort_key,
        )
        parity_relations = [
            stripe.to_dict()["parity_relation_valid"]
            for stripe in target.stripes
        ]
        return {
            "volume_id": self.layout.volume_id,
            "source_layout_version": self.layout.layout_version,
            "target_layout_version": target.layout_version,
            "algorithm": "sha256",
            "entries": entries,
            "summary": {
                "entry_count": len(entries),
                **counts,
                "final_status_counts": final_counts,
                "all_active_blocks_consistent": all(
                    entry.get("final_status", entry["status"]) == "consistent"
                    for entry in entries
                    if entry["phase"] == "active"
                ),
                "all_parity_relations_valid": all(parity_relations),
                "parity_relation_valid_count": sum(parity_relations),
                "parity_relation_count": len(parity_relations),
                "inconsistent_stripe_ids": inconsistent_stripes,
            },
        }

    def _hash_entry(
        self,
        target: TargetBlock,
        *,
        source: SourceBlock | None,
        phase: str,
        before_hash: str | None,
    ) -> dict[str, Any]:
        initial_status = target.initial_status
        if target.missing:
            initial_status = "missing"
        final_status = (
            "consistent"
            if not target.missing and target.stored == target.canonical
            else ("missing" if target.missing else "inconsistent")
        )
        return {
            "phase": phase,
            "block_id": target.block_id,
            "target_block_id": target.block_id,
            "source_block_id": target.source_block_id,
            "stripe_id": target.source_stripe_id,
            "target_stripe_id": target.stripe_id,
            "role": target.role,
            "disk_id": target.disk_id,
            "position": target.position,
            "logical_offset": target.logical_offset,
            "length": target.length,
            "before_hash": before_hash,
            "after_hash": target.hash,
            "expected_hash": target.expected_hash,
            "source_after_write_hash": (
                source.active_hash if source is not None else None
            ),
            "status": initial_status,
            "initial_status": initial_status,
            "final_status": final_status,
            "recovery_status": target.recovery_status,
            "parity_recomputed": target.parity_recomputed,
            "snapshot_ids": sorted(target.snapshot_ids),
            "copy_on_write": target.copy_on_write,
            "changed": before_hash is not None and before_hash != target.hash,
            "changed_by_active_write": (
                source is not None
                and source.original_hash != source.active_hash
            ),
            "status_reason": (
                "snapshot_retained"
                if initial_status == "snapshot_only"
                else (
                    initial_status
                    if initial_status != "consistent"
                    else (
                        "parity_recomputed_or_active_write"
                        if before_hash is not None and before_hash != target.hash
                        else "hash_match"
                    )
                )
            ),
        }

    def _snapshot_bytes(self, snapshot: Snapshot) -> tuple[bytes, int]:
        buffer = bytearray(snapshot.length)
        covered = 0
        for stripe in self.layout.stripes:
            for block in stripe.data_blocks:
                block_start = block.logical_offset
                block_end = block_start + block.length
                overlap_start = max(snapshot.start, block_start)
                overlap_end = min(snapshot.end, block_end)
                if overlap_end <= overlap_start:
                    continue
                source_start = overlap_start - block_start
                source_end = overlap_end - block_start
                destination_start = overlap_start - snapshot.start
                destination_end = overlap_end - snapshot.start
                payload = block.stored_original[source_start:source_end]
                buffer[destination_start:destination_end] = payload
                covered += len(payload)
        return bytes(buffer), covered

    def _build_snapshot_protection(self, target: TargetLayout) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        protected_ids: set[str] = set()
        protected_blocks: dict[str, dict[str, Any]] = {}
        for snapshot in self.inputs.snapshots:
            if not snapshot.read_only:
                continue
            block_ids: list[str] = []
            cow_target_ids: list[str] = []
            for stripe in self.layout.stripes:
                for block in stripe.data_blocks:
                    end = block.logical_offset + block.length
                    if not snapshot.overlaps(block.logical_offset, end):
                        continue
                    block_ids.append(block.block_id)
                    protected_ids.add(block.block_id)
                    target_block = self.target_by_source_id.get(block.block_id)
                    protected = protected_blocks.setdefault(
                        block.block_id,
                        {
                            "block_id": block.block_id,
                            "stripe_id": block.stripe_id,
                            "logical_offset": block.logical_offset,
                            "end": block.logical_offset + block.length,
                            "snapshot_ids": set(),
                            "copy_on_write_target_block_ids": set(),
                        },
                    )
                    protected["snapshot_ids"].add(snapshot.snapshot_id)
                    if target_block is not None and target_block.block_id != block.block_id:
                        cow_target_ids.append(target_block.block_id)
                        protected["copy_on_write_target_block_ids"].add(
                            target_block.block_id
                        )
            before, coverage = self._snapshot_bytes(snapshot)
            after, after_coverage = self._snapshot_bytes(snapshot)
            rows.append(
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "start": snapshot.start,
                    "end": snapshot.end,
                    "length": snapshot.length,
                    "read_only": True,
                    "protected_block_ids": sorted(set(block_ids)),
                    "block_count": len(set(block_ids)),
                    "copy_on_write_target_block_ids": sorted(set(cow_target_ids)),
                    "before_hash": sha256_hex(before),
                    "after_hash": sha256_hex(after),
                    "content_unchanged": before == after,
                    "coverage_bytes": coverage,
                    "after_coverage_bytes": after_coverage,
                    "complete_coverage": coverage == snapshot.length,
                }
            )
        rows.sort(key=lambda row: (row["start"], row["end"], row["snapshot_id"]))
        flattened_blocks = [
            {
                **item,
                "snapshot_ids": sorted(item["snapshot_ids"]),
                "copy_on_write_target_block_ids": sorted(
                    item["copy_on_write_target_block_ids"]
                ),
            }
            for item in sorted(
                protected_blocks.values(),
                key=lambda item: (
                    item["logical_offset"],
                    item["block_id"],
                ),
            )
        ]
        return {
            "volume_id": self.layout.volume_id,
            "source_layout_version": self.layout.layout_version,
            "target_layout_version": target.layout_version,
            "snapshots": rows,
            "summary": {
                "snapshot_interval_count": len(rows),
                "protected_block_count": len(protected_ids),
                "protected_block_ids": sorted(protected_ids),
                "protected_blocks": flattened_blocks,
                "all_snapshot_ranges_unchanged": all(
                    row["content_unchanged"] for row in rows
                ),
            },
        }

    def _build_write_outcomes(self, target: TargetLayout) -> list[dict[str, Any]]:
        outcomes: list[dict[str, Any]] = []
        for write in self.inputs.writes:
            hits = self._write_block_hits.get(write.write_id, [])
            source_stripes = sorted(
                {block.stripe_id for block in hits}, key=identifier_sort_key
            )
            target_blocks = [
                self.target_by_source_id[block.block_id]
                for block in hits
                if block.block_id in self.target_by_source_id
            ]
            target_stripes = sorted(
                {block.stripe_id for block in target_blocks}, key=identifier_sort_key
            )
            affected = any(
                stripe_id in self.affected_ids for stripe_id in source_stripes
            )
            snapshot_ids = sorted(
                {
                    snapshot.snapshot_id
                    for snapshot in self.inputs.snapshots
                    if snapshot.read_only
                    and snapshot.overlaps(
                        write.logical_offset, write.logical_offset + write.length
                    )
                }
            )
            content_missing = bool(write.metadata.get("content_missing"))
            if content_missing:
                handling = "position_only"
            elif affected:
                handling = "migrate_before_write"
            elif snapshot_ids or any(block.copy_on_write for block in hits):
                handling = "copy_on_write"
            else:
                handling = "in_place"
            batch_numbers = sorted(
                {
                    batch_no
                    for stripe_id in source_stripes
                    if (batch_no := self._batch_for_source(stripe_id)) is not None
                }
            )
            outcomes.append(
                {
                    **write.to_dict(),
                    "source_stripe_ids": source_stripes,
                    "target_stripe_ids": target_stripes,
                    "source_block_ids": [block.block_id for block in hits],
                    "target_block_ids": [block.block_id for block in target_blocks],
                    "snapshot_ids": snapshot_ids,
                    "handling": handling,
                    "batch_numbers": batch_numbers,
                    "pending_migration": affected and not content_missing,
                    "content_applied": not content_missing,
                    "final_content_hash": sha256_hex(write.content),
                }
            )
        return outcomes

    def _build_capacity_ledger(
        self,
        target: TargetLayout,
        affected: list[dict[str, Any]],
        plan: dict[str, Any],
        recovery: dict[str, Any],
        protection: dict[str, Any],
    ) -> dict[str, Any]:
        source_effective_capacity = (
            sum(stripe.data_width for stripe in self.layout.stripes)
            * self.layout.chunk_size
        )
        target_effective_capacity = (
            sum(target.data_width for _ in target.stripes) * target.chunk_size
        )
        source_data_bytes = sum(
            block.length
            for stripe in self.layout.stripes
            for block in stripe.data_blocks
        )
        target_data_bytes = sum(block.length for block in target.data_blocks())
        migration_total = plan["summary"]["migration_total_bytes"]
        batch_total = sum(batch["total_bytes"] for batch in plan["batches"])
        protected_count = protection["summary"]["protected_block_count"]
        protected_ids = set(protection["summary"]["protected_block_ids"])
        affected_data_blocks = [
            block
            for stripe in self.layout.stripes
            if stripe.stripe_id in self.affected_ids
            for block in stripe.data_blocks
        ]
        parity_recomputed = sum(
            1
            for stripe in target.stripes
            if stripe.parity_block is not None
            and stripe.parity_block.parity_recomputed
        )
        parity_relations = [
            stripe.to_dict()["parity_relation_valid"]
            for stripe in target.stripes
        ]
        if migration_total != batch_total:
            self.anomalies.append(
                {
                    "stripe_id": None,
                    "block_id": None,
                    "reason": "migration_total_mismatch",
                    "detail": (
                        f"ledger={migration_total}, batch_plan={batch_total}"
                    ),
                }
            )
        if protected_count != len(protected_ids):
            self.anomalies.append(
                {
                    "stripe_id": None,
                    "block_id": None,
                    "reason": "snapshot_protection_count_mismatch",
                    "detail": (
                        f"summary={protected_count}, unique_ids={len(protected_ids)}"
                    ),
                }
            )
        return {
            "volume_id": self.layout.volume_id,
            "source_layout_version": self.layout.layout_version,
            "target_layout_version": target.layout_version,
            "source_disk_count": self.layout.disk_count,
            "target_disk_count": target.disk_count,
            "source_stripe_count": len(self.layout.stripes),
            "target_stripe_count": len(target.stripes),
            "source_effective_data_capacity_bytes": source_effective_capacity,
            "target_effective_data_capacity_bytes": target_effective_capacity,
            "source_usable_capacity_bytes": source_effective_capacity,
            "target_usable_capacity_bytes": target_effective_capacity,
            "capacity_delta_bytes": (
                target_effective_capacity - source_effective_capacity
            ),
            "source_stored_data_bytes": source_data_bytes,
            "target_stored_data_bytes": target_data_bytes,
            "source_volume_block_bytes": sum(
                block.length for block in self.layout.all_blocks()
            ),
            "target_volume_block_bytes": sum(
                block.length for block in target.all_blocks()
            ),
            "migration_total_bytes": migration_total,
            "migration_block_total_bytes": migration_total,
            "migration_data_bytes": plan["summary"]["migration_data_bytes"],
            "migration_data_total_bytes": plan["summary"][
                "migration_data_total_bytes"
            ],
            "migration_parity_bytes": plan["summary"]["migration_parity_bytes"],
            "batch_plan_migration_total_bytes": batch_total,
            "batch_plan_migration_data_total_bytes": sum(
                int(batch["data_bytes"]) for batch in plan["batches"]
            ),
            "parity_recomputed_count": parity_recomputed,
            "parity_relation_valid_count": sum(parity_relations),
            "parity_relation_count": len(parity_relations),
            "affected_stripe_count": len(affected),
            "affected_data_block_count": len(affected_data_blocks),
            "snapshot_protection_interval_count": protection["summary"][
                "snapshot_interval_count"
            ],
            "snapshot_protected_block_count": protected_count,
            "excluded_reclaim_block_count": protected_count,
            "reclaimable_migrated_block_count": sum(
                1
                for block in affected_data_blocks
                if block.block_id not in protected_ids
            ),
            "recoverable_stripe_count": len(recovery["recoverable_stripes"]),
            "unrecoverable_stripe_count": len(recovery["unrecoverable_stripes"]),
            "migration_total_matches_batch_plan": migration_total == batch_total,
            "migration_data_total_matches_batch_plan": (
                plan["summary"]["migration_data_total_bytes"]
                == sum(int(batch["data_bytes"]) for batch in plan["batches"])
            ),
            "protection_count_matches_snapshot_list": (
                protected_count == len(protected_ids)
            ),
            "protection_count_matches_flat_block_list": (
                protected_count
                == len(protection["summary"]["protected_blocks"])
            ),
        }

    def _collect_anomalies(
        self,
        target: TargetLayout,
        recovery: dict[str, Any],
        protection: dict[str, Any],
        plan: dict[str, Any],
    ) -> list[dict[str, Any]]:
        for stripe in target.stripes:
            for block in stripe.all_blocks():
                if block.initial_status in ("inconsistent", "missing"):
                    reason = (
                        "block_missing"
                        if block.initial_status == "missing"
                        else "block_hash_mismatch"
                    )
                    detail = "target block cannot be recovered"
                    if block.recovery_status == "recovered":
                        detail = "target block recovered from stripe parity"
                    self.anomalies.append(
                        {
                            "stripe_id": stripe.stripe_id,
                            "block_id": block.block_id,
                            "position": block.position,
                            "disk_id": block.disk_id,
                            "reason": reason,
                            "detail": detail,
                        }
                    )
        for row in protection["snapshots"]:
            if not row["complete_coverage"]:
                self.anomalies.append(
                    {
                        "stripe_id": None,
                        "block_id": None,
                        "reason": "snapshot_range_partial_coverage",
                        "detail": (
                            f"snapshot {row['snapshot_id']} covered "
                            f"{row['coverage_bytes']}/{row['length']} bytes"
                        ),
                    }
                )
        for item in recovery["unrecoverable_stripes"]:
            self.anomalies.append(
                {
                    "stripe_id": item["new_stripe_id"],
                    "block_id": None,
                    "reason": "stripe_unrecoverable",
                    "detail": (
                        "more than one block is invalid or reconstruction "
                        "does not match the source"
                    ),
                }
            )
        if plan["summary"]["affected_stripe_count"] != len(self.affected_ids):
            self.anomalies.append(
                {
                    "stripe_id": None,
                    "block_id": None,
                    "reason": "affected_stripe_count_mismatch",
                    "detail": (
                        f"plan={plan['summary']['affected_stripe_count']}, "
                        f"mapping={len(self.affected_ids)}"
                    ),
                }
            )
        unique: dict[str, dict[str, Any]] = {}
        for anomaly in self.anomalies:
            key = stable_json(anomaly)
            unique[key] = anomaly
        return sorted(
            unique.values(),
            key=lambda item: (
                identifier_sort_key(item.get("stripe_id") or 0),
                str(item.get("block_id") or ""),
                str(item.get("reason") or ""),
            ),
        )

