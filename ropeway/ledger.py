"""Append-only runtime consumption ledger with exactly-once binding guard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .util import LedgerDuplicateError, append_jsonl, ensure_dir, read_jsonl


class RuntimeLedger:
    """JSONL event log.

    Rows are immutable events (``plan_bind`` / ``microbatch_consumed`` /
    ``sample_recompute`` / ``step_committed`` / ``checkpoint_event``).
    The in-memory binding map enforces that one ``event_id`` is bound to at
    most one optimizer step; a conflicting claim raises
    :class:`LedgerDuplicateError` with business code
    ``E_LEDGER_DUPLICATE_SAMPLE``.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        ensure_dir(self.path.parent)
        self.rows: list[dict[str, Any]] = read_jsonl(self.path)
        self._bindings: dict[str, dict[str, Any]] = {}
        for row in self.rows:
            if row.get("kind") == "plan_bind":
                self._bindings[row["event_id"]] = row

    def _append(self, kind: str, **fields: Any) -> dict[str, Any]:
        row = {"ledger_seq": len(self.rows) + 1, "kind": kind, **fields}
        append_jsonl(self.path, row)
        self.rows.append(row)
        return row

    def bind_sample(self, record: dict[str, Any]) -> dict[str, Any]:
        event_id = record["event_id"]
        existing = self._bindings.get(event_id)
        if existing is not None and int(existing["step_index"]) != int(record["step_index"]):
            raise LedgerDuplicateError(
                event_id, int(existing["step_index"]), int(record["step_index"])
            )
        if existing is not None:
            # Idempotent re-push of the same canonical binding (e.g. a fragment
            # batch re-uploaded): no new ledger event, no second consumption.
            return existing
        row = self._append(
            "plan_bind",
            event_id=event_id,
            step_index=record["step_index"],
            mb_index=record["mb_index"],
            dp_rank=record["dp_rank"],
            slot_in_accum=record["slot_in_accum"],
            reordered_index=record["reordered_index"],
            fragment_id=record.get("fragment_id"),
        )
        self._bindings[event_id] = row
        return row

    def microbatch_consumed(self, mb: dict[str, Any], *, attempt: int = 0,
                           note: str = "") -> dict[str, Any]:
        return self._append(
            "microbatch_consumed",
            mb_index=mb["mb_index"],
            step_index=mb["step_index"],
            dp_rank=mb["dp_rank"],
            slot_in_accum=mb["slot_in_accum"],
            sample_event_ids=mb["sample_event_ids"],
            sample_count=mb["size"],
            attempt=attempt,
            is_recompute=attempt > 0,
            note=note,
        )

    def sample_recompute(self, event_id: str, mb_index: int, step_index: int,
                         dp_rank: int, attempt: int) -> dict[str, Any]:
        return self._append(
            "sample_recompute",
            event_id=event_id, mb_index=mb_index, step_index=step_index,
            dp_rank=dp_rank, attempt=attempt,
        )

    def step_committed(self, step_index: int, *, committed_step_count: int,
                       shard_count: int, checkpoint_dir: str) -> dict[str, Any]:
        return self._append(
            "step_committed",
            step_index=step_index,
            committed_step_count=committed_step_count,
            shard_count=shard_count,
            checkpoint_dir=checkpoint_dir,
        )

    def checkpoint_event(self, event: str, **fields: Any) -> dict[str, Any]:
        return self._append("checkpoint_event", event=event, **fields)

    def duplicate_claim_probe(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        """Re-push already-bound records with their unchanged assignment.

        The kernel must treat a duplicate batch upload as idempotent: zero new
        bindings and zero conflicts.
        """
        refusals: list[dict[str, Any]] = []
        skipped = 0
        for record in records:
            try:
                self.bind_sample(record)
                skipped += 1
            except LedgerDuplicateError as exc:
                refusals.append({
                    "event_id": exc.event_id,
                    "code": exc.code,
                    "existing_step_index": exc.existing_step,
                    "refused_step_index": exc.new_step,
                })
        return {
            "probed_records": len(records),
            "idempotent_same_binding": skipped,
            "refused_conflicting_claims": len(refusals),
            "refusals": refusals,
            "invariant_holds": not refusals and skipped == len(records),
        }

    def conflicting_step_probe(self, records: list[dict[str, Any]],
                               new_step: int = 99) -> dict[str, Any]:
        """Attempt the hazardous naive re-consumption into a different step.

        Every claim must be rejected with E_LEDGER_DUPLICATE_SAMPLE so the same
        sample can never be consumed in two optimizer steps.
        """
        refusals: list[dict[str, Any]] = []
        for record in records:
            conflicting = dict(record)
            conflicting["step_index"] = new_step
            conflicting["optimizer_step"] = new_step
            try:
                self.bind_sample(conflicting)
            except LedgerDuplicateError as exc:
                refusals.append({
                    "event_id": exc.event_id,
                    "code": exc.code,
                    "existing_step_index": exc.existing_step,
                    "refused_step_index": exc.new_step,
                })
        return {
            "probed_records": len(records),
            "attempted_other_step": new_step,
            "refused_claims": len(refusals),
            "refusals_sample": refusals[:10],
            "invariant_holds": len(refusals) == len(records),
        }
