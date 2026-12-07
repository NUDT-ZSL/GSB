"""Page-wise correction orchestration and report assembly."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .decoding import compare_position, verify_batch
from .residency import ResidencyError, build_residency_plan, validate_pair
from .simulation import DeterministicModels
from .store import StateStore


class InjectedFailure(RuntimeError):
    """A deliberate test interruption after a committed page checkpoint."""

    def __init__(self, page_order: int, position: int, records_committed: int):
        super().__init__(
            f"injected failure after page {page_order} position {position} "
            f"({records_committed} committed records)"
        )
        self.page_order = page_order
        self.position = position
        self.records_committed = records_committed


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _stable_json_load(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _token_map(run_tokens: list[str], line_lengths: list[int]) -> list[str]:
    lines: list[str] = []
    cursor = 0
    for length in line_lengths:
        lines.append("".join(run_tokens[cursor : cursor + length]))
        cursor += length
    if cursor < len(run_tokens):
        lines.append("".join(run_tokens[cursor:]))
    return lines


def _round_floats(value: Any, digits: int = 12) -> Any:
    if isinstance(value, float):
        return round(value, digits)
    if isinstance(value, list):
        return [_round_floats(item, digits) for item in value]
    if isinstance(value, dict):
        return {key: _round_floats(item, digits) for key, item in value.items()}
    return value


class CorrectionService:
    def __init__(
        self,
        batch: dict[str, Any],
        models: dict[str, Any],
        db_path: str | Path,
    ):
        self.batch = batch
        self.models = models
        self._validate_inputs()
        self.manifest_hash = _canonical_hash(batch)
        self.models_hash = _canonical_hash(models)
        self.plan = build_residency_plan(models)
        selected = self.plan["selected_pair"]
        self.simulator = DeterministicModels(models, models["vocabulary"])
        self.store = StateStore(db_path)
        self._created = self.store.initialize_batch(
            batch=batch,
            models=models,
            manifest_hash=self.manifest_hash,
            models_hash=self.models_hash,
            initial_pair=selected,
        )
        self._fault_limit = 0
        self._records_this_run = 0
        self._persist_progress()

    @classmethod
    def from_files(
        cls,
        batch_path: str | Path,
        models_path: str | Path,
        db_path: str | Path,
    ) -> "CorrectionService":
        return cls(
            batch=_stable_json_load(batch_path),
            models=_stable_json_load(models_path),
            db_path=db_path,
        )

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "CorrectionService":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _validate_inputs(self) -> None:
        for key in ("batch_id", "volume_id", "seed", "pages", "truth"):
            if key not in self.batch:
                raise ValueError(f"batch manifest is missing {key}")
        for key in (
            "seed",
            "budget_mb",
            "vocabulary",
            "draft_models",
            "target_models",
        ):
            if key not in self.models:
                raise ValueError(f"model declaration is missing {key}")
        if int(self.batch["seed"]) != int(self.models["seed"]):
            raise ValueError("batch and model declarations use different seeds")
        if self.batch["volume_id"] != self.models["volume_id"]:
            raise ValueError("batch and model declarations use different volumes")

        pages = self.batch["pages"]
        orders = [int(page["page_order"]) for page in pages]
        if orders != list(range(1, len(pages) + 1)):
            raise ValueError("page_order must be contiguous starting at 1")
        if len({page["page_id"] for page in pages}) != len(pages):
            raise ValueError("page_id values must be unique")

        page_count = len(pages)
        events = self.batch.get("switch_events", [])
        seen_ids: set[str] = set()
        for index, event in enumerate(events):
            event_id = str(event.get("event_id", ""))
            if not event_id or event_id in seen_ids:
                raise ValueError(f"switch event {index} has a missing or duplicate event_id")
            seen_ids.add(event_id)
            boundary = int(event.get("after_page_order", 0))
            if boundary < 0 or boundary > page_count:
                raise ValueError(
                    f"switch event {event_id} has out-of-range boundary {boundary}"
                )
            disposition = event.get("inflight_disposition", "retain")
            if disposition not in {"retain", "rework"}:
                raise ValueError(
                    f"switch event {event_id} has unsupported inflight_disposition {disposition}"
                )

        truth_orders = self.batch["truth"].get("page_orders", [])
        if [int(order) for order in truth_orders] != orders:
            raise ValueError("embedded truth page order does not match the page manifest")
        if len(self.models["vocabulary"]) < 3:
            raise ValueError("model vocabulary must contain at least three tokens")

    def run(self, fault_after_records: int = 0) -> dict[str, Any]:
        if fault_after_records < 0:
            raise ValueError("fault_after_records must not be negative")
        self._fault_limit = fault_after_records
        self._records_this_run = 0
        self._persist_progress()

        while True:
            progress = self._progress()
            pending = self._pending_events()
            if pending:
                event = pending[0]
                if int(event["after_page_order"]) <= progress["last_completed_page_order"]:
                    self._apply_switch(event)
                    self._persist_progress()
                    continue

            in_progress = progress.get("in_progress_page")
            if in_progress is not None:
                page = self._page_by_order(int(in_progress["page_order"]))
                self._process_page(page)
                self._persist_progress()
                continue

            next_page: dict[str, Any] | None = None
            for page in self.batch["pages"]:
                run = self.store.latest_run(self.batch["batch_id"], int(page["page_order"]))
                if run is None or run["status"] == "in_progress":
                    next_page = page
                    break

            if next_page is None:
                if pending:
                    # All page boundaries up to the final page have been closed.
                    continue
                break

            run = self.store.latest_run(self.batch["batch_id"], int(next_page["page_order"]))
            if run is None:
                if next_page["status"] == "ready":
                    self._process_page(next_page)
                else:
                    self._finalize_nonready_page(next_page)
                self._persist_progress()
                continue
            if run["status"] == "in_progress":
                self._process_page(next_page)
                self._persist_progress()
                continue
            raise RuntimeError(f"unexpected run state for page {next_page['page_order']}: {run['status']}")

        self._persist_progress()
        return self.build_report()

    def _pending_events(self) -> list[dict[str, Any]]:
        applied = self.store.applied_switch_ids(self.batch["batch_id"])
        events = [
            event
            for event in self.batch.get("switch_events", [])
            if str(event["event_id"]) not in applied
        ]
        events.sort(
            key=lambda event: (
                int(event["after_page_order"]),
                int(event.get("sequence", 0)),
                str(event["event_id"]),
            )
        )
        return events

    def _page_by_order(self, page_order: int) -> dict[str, Any]:
        for page in self.batch["pages"]:
            if int(page["page_order"]) == page_order:
                return page
        raise KeyError(f"unknown page order: {page_order}")

    def _current_pair(self) -> dict[str, str]:
        meta = self.store.get_meta(self.batch["batch_id"])
        return {
            "draft_version": meta["current_draft_version"],
            "target_version": meta["current_target_version"],
        }

    def _process_page(self, page: dict[str, Any]) -> None:
        batch_id = self.batch["batch_id"]
        page_order = int(page["page_order"])
        latest = self.store.latest_run(batch_id, page_order)
        current_pair = self._current_pair()

        if latest is not None and latest["status"] == "in_progress":
            run = latest
            draft_version = run["draft_version"]
            target_version = run["target_version"]
        else:
            source_tokens = list("".join(page["derived_lines"]))
            target_tokens = self.simulator.target_tokens(page["page_id"], source_tokens)
            max_tokens = int(page["max_new_tokens"])
            if max_tokens != len(target_tokens):
                raise ValueError(
                    f"page {page['page_id']} declares {max_tokens} new tokens, "
                    f"but the source tokenization yields {len(target_tokens)}"
                )
            draft_version = current_pair["draft_version"]
            target_version = current_pair["target_version"]
            run = self.store.start_run(
                batch_id=batch_id,
                page=page,
                draft_version=draft_version,
                target_version=target_version,
                max_tokens=max_tokens,
            )

        source_tokens = list("".join(page["derived_lines"]))
        target_tokens = self.simulator.target_tokens(page["page_id"], source_tokens)
        max_tokens = int(run["max_tokens"])
        accepted_tokens = list(run["accepted_tokens"])
        position = len(accepted_tokens)
        round_index = int(run["round_index"])
        round_state = dict(run.get("round_state") or {})

        if max_tokens == 0:
            self.store.finish_run(batch_id, page_order, int(run["attempt"]), "completed", "no_tokens")
            return

        max_rounds = int(self.models.get("max_rounds_per_page", 128))
        threshold = float(self.models["acceptance_threshold"])
        low_threshold = float(self.models.get("low_confidence_threshold", threshold))
        lookahead = max(1, int(self.models.get("draft_lookahead", 4)))
        attempt = int(run["attempt"])

        while position < max_tokens:
            if round_index > max_rounds:
                self.store.finish_run(
                    batch_id, page_order, attempt, "aborted", "max_rounds_exceeded"
                )
                return

            if round_state:
                round_start = int(round_state["round_start"])
                proposal_tokens = list(round_state["proposal_tokens"])
                draft_distributions = [
                    np.asarray(value, dtype=np.float64)
                    for value in round_state["draft_distributions"]
                ]
                target_distributions = [
                    np.asarray(value, dtype=np.float64)
                    for value in round_state["target_distributions"]
                ]
                next_offset = int(round_state["next_offset"])
                stored_round_index = int(round_state["round_index"])
                if stored_round_index != round_index:
                    raise RuntimeError(
                        f"round state/index mismatch on page {page_order}: "
                        f"{stored_round_index} != {round_index}"
                    )
                if position != round_start + next_offset:
                    raise RuntimeError(
                        f"accepted prefix/round state mismatch on page {page_order}: "
                        f"position {position}, round start {round_start}, "
                        f"next offset {next_offset}"
                    )
            else:
                round_start = position
                count = min(lookahead, max_tokens - position)
                proposal_tokens = []
                draft_distributions = []
                target_distributions = []
                for offset in range(count):
                    absolute_position = round_start + offset
                    draft_distribution, candidate = self.simulator.draft(
                        page_id=page["page_id"],
                        target_token=target_tokens[absolute_position],
                        position=absolute_position,
                        round_index=round_index,
                        draft_version=draft_version,
                        target_version=target_version,
                    )
                    target_distribution = self.simulator.target(
                        page_id=page["page_id"],
                        target_token=target_tokens[absolute_position],
                        position=absolute_position,
                        round_index=round_index,
                        draft_version=draft_version,
                        target_version=target_version,
                    )
                    proposal_tokens.append(candidate)
                    draft_distributions.append(draft_distribution)
                    target_distributions.append(target_distribution)
                round_state = {
                    "round_start": round_start,
                    "round_index": round_index,
                    "next_offset": 0,
                    "proposal_tokens": proposal_tokens,
                    "draft_distributions": [
                        distribution.tolist() for distribution in draft_distributions
                    ],
                    "target_distributions": [
                        distribution.tolist() for distribution in target_distributions
                    ],
                }
                self.store.set_round_state(
                    batch_id, page_order, attempt, round_state
                )
                next_offset = 0

            decisions = verify_batch(
                draft_distributions, target_distributions, acceptance_threshold=threshold
            )
            rejected = False
            for offset in range(next_offset, len(proposal_tokens)):
                decision = decisions[offset]
                absolute_position = round_start + offset
                accepted = bool(decision.accepted)
                target_token = proposal_tokens[offset]
                if not accepted:
                    target_token = self.simulator.vocabulary[
                        int(np.argmax(target_distributions[offset]))
                    ]

                low_confidence = bool(
                    not decision.distributions_equal
                    and decision.divergence >= low_threshold
                )
                record = {
                    "page_id": page["page_id"],
                    "position": absolute_position,
                    "round_index": round_index,
                    "draft_version": draft_version,
                    "target_version": target_version,
                    "draft_token": proposal_tokens[offset],
                    "target_token": target_token,
                    "accepted": accepted,
                    "distributions_equal": decision.distributions_equal,
                    "metric": decision.metric,
                    "divergence": decision.divergence,
                    "acceptance_threshold": threshold,
                    "basis": decision.basis,
                    "low_confidence": low_confidence,
                    "draft_distribution": draft_distributions[offset].tolist(),
                    "target_distribution": target_distributions[offset].tolist(),
                }

                if accepted:
                    accepted_tokens.append(target_token)
                    position = absolute_position + 1
                    next_round = (
                        round_index + 1
                        if offset == len(proposal_tokens) - 1
                        else round_index
                    )
                    next_state = (
                        {}
                        if offset == len(proposal_tokens) - 1
                        else {
                            **round_state,
                            "next_offset": offset + 1,
                        }
                    )
                    self.store.checkpoint_accept(
                        batch_id=batch_id,
                        page_order=page_order,
                        attempt=attempt,
                        record=record,
                        accepted_tokens=accepted_tokens,
                        round_index=next_round,
                        round_state=next_state,
                    )
                    round_index = next_round
                    round_state = next_state
                    self._record_committed(page_order, absolute_position)
                    if self._fault_limit and self._records_this_run >= self._fault_limit:
                        raise InjectedFailure(
                            page_order, absolute_position, self._records_this_run
                        )
                    continue

                discarded = proposal_tokens[offset + 1 :]
                accepted_tokens.append(target_token)
                self.store.checkpoint_rejection(
                    batch_id=batch_id,
                    page_order=page_order,
                    attempt=attempt,
                    record=record,
                    accepted_tokens=accepted_tokens,
                    round_index=round_index + 1,
                    round_state={},
                    fallback={
                        "position": absolute_position,
                        "round_index": round_index,
                        "discarded_count": len(discarded),
                        "discarded_tokens": discarded,
                        "resampled_token": target_token,
                        "reason": "first_rejected_position",
                    },
                )
                position = absolute_position + 1
                round_index += 1
                round_state = {}
                rejected = True
                self._record_committed(page_order, absolute_position)
                if self._fault_limit and self._records_this_run >= self._fault_limit:
                    raise InjectedFailure(
                        page_order, absolute_position, self._records_this_run
                    )
                break

            if not rejected:
                position = round_start + len(proposal_tokens)

        self._complete_page(page=page, attempt=attempt, run=run, end_reason="max_length")

    def _record_committed(self, page_order: int, position: int) -> None:
        self._records_this_run += 1
        self._persist_progress()

    def _complete_page(
        self,
        page: dict[str, Any],
        attempt: int,
        run: dict[str, Any],
        end_reason: str,
    ) -> None:
        batch_id = self.batch["batch_id"]
        page_order = int(page["page_order"])
        records = self.store.accept_records(batch_id, page_order, attempt)
        fallbacks = self.store.fallback_segments(batch_id, page_order, attempt)
        token_by_position = {
            int(record["position"]): record["target_token"] for record in records
        }
        fallback_positions = [int(item["position"]) for item in fallbacks]
        continuations: dict[int, list[str]] = {}
        for index, fallback in enumerate(fallbacks):
            current_position = int(fallback["position"])
            next_position = (
                fallback_positions[index + 1]
                if index + 1 < len(fallback_positions)
                else int(run["max_tokens"]) + 1
            )
            continuations[int(fallback["segment_index"])] = [
                token_by_position[position]
                for position in range(current_position + 1, next_position)
                if position in token_by_position
            ]
        self.store.set_fallback_continuations(
            batch_id, page_order, attempt, continuations
        )
        self.store.finish_run(
            batch_id, page_order, attempt, "completed", end_reason
        )

    def _finalize_nonready_page(self, page: dict[str, Any]) -> None:
        pair = self._current_pair()
        status = "skipped" if page["status"] == "skipped" else "aborted"
        reason = "source_skipped" if status == "skipped" else "source_aborted"
        self.store.start_run(
            batch_id=self.batch["batch_id"],
            page=page,
            draft_version=pair["draft_version"],
            target_version=pair["target_version"],
            max_tokens=int(page["max_new_tokens"]),
            status=status,
            end_reason=reason,
        )

    def _sequence_contiguous_through(self, limit: int) -> bool:
        for page_order in range(1, limit + 1):
            run = self.store.latest_run(self.batch["batch_id"], page_order)
            if run is None or run["status"] == "in_progress":
                return False
        return True

    def _apply_switch(self, event: dict[str, Any]) -> None:
        batch_id = self.batch["batch_id"]
        current = self._current_pair()
        meta = self.store.get_meta(batch_id)
        after_page_order = int(event["after_page_order"])
        page_count = len(self.batch["pages"])
        desired_draft = event.get("draft_version") or current["draft_version"]
        desired_target = event.get("target_version") or current["target_version"]
        requested_disposition = str(event.get("inflight_disposition", "retain"))
        ledger: dict[str, Any] = {
            "event_id": str(event["event_id"]),
            "sequence": int(event.get("sequence", 0)),
            "after_page_order": after_page_order,
            "from_draft_version": current["draft_version"],
            "from_target_version": current["target_version"],
            "to_draft_version": desired_draft,
            "to_target_version": desired_target,
            "inflight_page_order": after_page_order if after_page_order > 0 else None,
            "inflight_disposition": requested_disposition,
            "sequence_contiguous": self._sequence_contiguous_through(after_page_order),
            "cross_version_mixed": self.store.cross_version_mixed(batch_id),
            "resulting_next_page_order": (
                after_page_order + 1 if after_page_order < page_count else None
            ),
            "detail": {
                "declared_at_boundary": after_page_order,
                "current_pair_before": dict(current),
            },
        }

        if after_page_order > 0 and not ledger["sequence_contiguous"]:
            ledger["status"] = "rejected"
            ledger["inflight_disposition"] = "retain_terminal"
            ledger["rejection_reason"] = "page boundary was not finalized before switch"
            self.store.apply_switch(batch_id, ledger, new_pair=None)
            return
        if ledger["cross_version_mixed"]:
            ledger["status"] = "rejected"
            ledger["inflight_disposition"] = "retain_terminal"
            ledger["rejection_reason"] = "existing page runs contain cross-version records"
            self.store.apply_switch(batch_id, ledger, new_pair=None)
            return

        try:
            new_pair = validate_pair(self.models, desired_draft, desired_target)
        except ResidencyError as exc:
            ledger["status"] = "rejected"
            ledger["inflight_disposition"] = "retain_terminal"
            ledger["rejection_reason"] = str(exc)
            self.store.apply_switch(batch_id, ledger, new_pair=None)
            return

        supersede: tuple[int, int] | None = None
        disposition = requested_disposition
        if after_page_order > 0 and requested_disposition == "rework":
            run = self.store.latest_run(batch_id, after_page_order)
            if run is not None and run["status"] == "completed":
                supersede = (after_page_order, int(run["attempt"]))
                disposition = "rework"
            else:
                disposition = "retain_terminal"
        elif after_page_order > 0:
            disposition = "retain_completed_page"

        ledger["inflight_disposition"] = disposition
        ledger["status"] = "applied"
        ledger["detail"]["residency_validation"] = {
            "estimated_mb": new_pair["estimated_mb"],
            "margin_mb": new_pair["margin_mb"],
        }
        self.store.apply_switch(
            batch_id,
            ledger,
            new_pair={
                "draft_version": desired_draft,
                "target_version": desired_target,
            },
            supersede=supersede,
        )

    def _progress(self) -> dict[str, Any]:
        batch_id = self.batch["batch_id"]
        pages = self.batch["pages"]
        runs: dict[int, dict[str, Any] | None] = {
            int(page["page_order"]): self.store.latest_run(
                batch_id, int(page["page_order"])
            )
            for page in pages
        }
        page_count = len(pages)

        last_finalized = 0
        for page_order in range(1, page_count + 1):
            run = runs[page_order]
            if run is not None and run["status"] != "in_progress":
                last_finalized = page_order
            else:
                break
        next_page_order = last_finalized + 1 if last_finalized < page_count else None

        processed: list[dict[str, Any]] = []
        unprocessed: list[dict[str, Any]] = []
        aborted: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        in_progress_page: dict[str, Any] | None = None

        for page in pages:
            page_order = int(page["page_order"])
            run = runs[page_order]
            descriptor = {"page_order": page_order, "page_id": page["page_id"]}
            status = run["status"] if run is not None else None
            if status == "completed":
                processed.append(descriptor)
            elif status == "aborted":
                aborted.append(descriptor)
            elif status == "skipped":
                skipped.append(descriptor)
            elif status == "in_progress":
                unprocessed.append(descriptor)
                if in_progress_page is None:
                    in_progress_page = descriptor
            elif page["status"] == "ready":
                unprocessed.append(descriptor)

        current = self._current_pair()
        return {
            "last_completed_page_order": last_finalized,
            "next_page_order": next_page_order,
            "processed_pages": processed,
            "unprocessed_pages": unprocessed,
            "aborted_pages": aborted,
            "skipped_pages": skipped,
            "in_progress_page": in_progress_page,
            "current_draft_version": current["draft_version"],
            "current_target_version": current["target_version"],
        }

    def _persist_progress(self) -> dict[str, Any]:
        progress = self._progress()
        self.store.save_progress(
            self.batch["batch_id"],
            progress,
            {
                "draft_version": progress["current_draft_version"],
                "target_version": progress["current_target_version"],
            },
        )
        return progress

    def build_report(self) -> dict[str, Any]:
        batch_id = self.batch["batch_id"]
        progress = self._progress()
        page_reports: list[dict[str, Any]] = []
        low_confidence_pages: list[dict[str, Any]] = []
        active_runs: list[dict[str, Any]] = []

        for page in self.batch["pages"]:
            page_order = int(page["page_order"])
            run = self.store.latest_run(batch_id, page_order)
            if run is None:
                page_reports.append(
                    {
                        "page_order": page_order,
                        "page_id": page["page_id"],
                        "initial_status": page["status"],
                        "status": "unprocessed",
                        "draft_version": None,
                        "target_version": None,
                        "attempt": None,
                        "source_lines": page["derived_lines"],
                        "corrected_lines": [],
                        "corrected_text": "",
                        "accepted_prefix_lines": [],
                        "accepted_prefix_text": "",
                        "end_reason": None,
                        "accepted_count": 0,
                        "accept_records": [],
                        "truncations": [],
                        "fallback_segments": [],
                        "low_confidence": {"flagged": False, "positions": []},
                    }
                )
                continue

            active_runs.append(run)
            records = self.store.accept_records(batch_id, page_order, int(run["attempt"]))
            fallbacks = self.store.fallback_segments(batch_id, page_order, int(run["attempt"]))
            clean_records = _round_floats(records)
            clean_fallbacks = _round_floats(fallbacks)
            accepted_tokens = list(run["accepted_tokens"])
            corrected_lines = (
                _token_map(accepted_tokens, page["line_token_counts"])
                if run["status"] == "completed"
                else []
            )
            accepted_prefix_lines = _token_map(
                accepted_tokens, page["line_token_counts"]
            )
            corrected_text = "\n".join(corrected_lines)
            low_positions = [
                {
                    "position": record["position"],
                    "round_index": record["round_index"],
                    "accepted": record["accepted"],
                    "basis": record["basis"],
                    "divergence": record["divergence"],
                    "metric": record["metric"],
                    "draft_token": record["draft_token"],
                    "target_token": record["target_token"],
                }
                for record in clean_records
                if record["low_confidence"]
            ]
            if low_positions:
                low_confidence_pages.append(
                    {
                        "page_order": page_order,
                        "page_id": page["page_id"],
                        "positions": low_positions,
                    }
                )
            page_reports.append(
                {
                    "page_order": page_order,
                    "page_id": page["page_id"],
                    "initial_status": page["status"],
                    "status": run["status"],
                    "draft_version": run["draft_version"],
                    "target_version": run["target_version"],
                    "attempt": run["attempt"],
                    "source_lines": page["derived_lines"],
                    "corrected_lines": corrected_lines,
                    "corrected_text": corrected_text,
                    "accepted_prefix_lines": accepted_prefix_lines,
                    "accepted_prefix_text": "".join(accepted_tokens),
                    "end_reason": run["end_reason"],
                    "accepted_count": run["accepted_count"],
                    "accept_records": clean_records,
                    "truncations": [item["position"] for item in clean_fallbacks],
                    "fallback_segments": clean_fallbacks,
                    "low_confidence": {
                        "flagged": bool(low_positions),
                        "positions": low_positions,
                    },
                }
            )

        switch_ledger = self.store.switch_ledger(batch_id)
        version_segments = self._version_segments(active_runs)
        sequence_check = self._sequence_check(active_runs)
        truth_check = self._truth_check(page_reports, progress)

        residency = _round_floats(self.plan)
        residency["current_pair"] = self._current_pair()
        truth = self.batch["truth"]
        report = {
            "schema_version": 1,
            "batch_id": batch_id,
            "volume_id": self.batch["volume_id"],
            "seed": int(self.batch["seed"]),
            "manifest_hash": self.manifest_hash,
            "models_hash": self.models_hash,
            "residency": residency,
            "acceptance_threshold": float(self.models["acceptance_threshold"]),
            "low_confidence_threshold": float(
                self.models.get("low_confidence_threshold", self.models["acceptance_threshold"])
            ),
            "pages": page_reports,
            "low_confidence_pages": low_confidence_pages,
            "switch_ledger": switch_ledger,
            "version_segments": version_segments,
            "page_sequence_check": sequence_check,
            "progress": progress,
            "truth_check": truth_check,
            "truth": truth,
            "complete": bool(
                progress["next_page_order"] is None
                and progress["in_progress_page"] is None
                and not self._pending_events()
            ),
        }
        return _round_floats(report)

    def _version_segments(self, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        segments: list[dict[str, Any]] = []
        for run in sorted(runs, key=lambda item: int(item["page_order"])):
            pair = (run["draft_version"], run["target_version"])
            if (
                not segments
                or (
                    segments[-1]["draft_version"],
                    segments[-1]["target_version"],
                )
                != pair
            ):
                segments.append(
                    {
                        "from_page_order": int(run["page_order"]),
                        "to_page_order": int(run["page_order"]),
                        "page_orders": [int(run["page_order"])],
                        "draft_version": run["draft_version"],
                        "target_version": run["target_version"],
                    }
                )
            else:
                segments[-1]["to_page_order"] = int(run["page_order"])
                segments[-1]["page_orders"].append(int(run["page_order"]))
        return segments

    def _sequence_check(self, runs: list[dict[str, Any]]) -> dict[str, Any]:
        orders = [int(run["page_order"]) for run in runs]
        expected = list(range(1, len(self.batch["pages"]) + 1))
        mixed = self.store.cross_version_mixed(self.batch["batch_id"])
        return {
            "active_page_orders": orders,
            "expected_page_orders": expected,
            "page_order_contiguous": orders == expected,
            "unique_active_attempts": len({(run["page_order"], run["attempt"]) for run in runs})
            == len(runs),
            "cross_version_mixed": mixed,
            "no_cross_version_mixing": not mixed,
        }

    def _truth_check(
        self, page_reports: list[dict[str, Any]], progress: dict[str, Any]
    ) -> dict[str, Any]:
        truth_pages = self.batch["truth"]["pages"]
        actual_by_order = {int(page["page_order"]): page for page in page_reports}
        status_map = {
            "completed": "corrected",
            "aborted": "aborted",
            "skipped": "skipped",
            "in_progress": "in_progress",
            "superseded": "superseded",
            "unprocessed": "unprocessed",
        }
        status_ok = True
        text_ok = True
        mismatches: list[dict[str, Any]] = []
        for order, expected in truth_pages.items():
            page = actual_by_order.get(int(order))
            if page is None:
                status_ok = False
                text_ok = False
                mismatches.append({"page_order": int(order), "reason": "missing page"})
                continue
            actual_status = status_map.get(page["status"], page["status"])
            if actual_status != expected["expected_final_status"]:
                status_ok = False
                mismatches.append(
                    {
                        "page_order": int(order),
                        "reason": "status",
                        "expected": expected["expected_final_status"],
                        "actual": actual_status,
                    }
                )
            if expected["expected_final_status"] == "corrected":
                if page["corrected_text"] != expected["corrected_text"]:
                    text_ok = False
                    mismatches.append(
                        {
                            "page_order": int(order),
                            "reason": "corrected_text",
                        }
                    )

        actual_unprocessed = [
            int(item["page_order"]) for item in progress["unprocessed_pages"]
        ]
        expected_unprocessed = [
            int(order) for order in self.batch["truth"]["expected_unprocessed_pages"]
        ]
        actual_processed = [
            int(item["page_order"]) for item in progress["processed_pages"]
        ]
        expected_processed = [
            int(order) for order in self.batch["truth"]["expected_processed_pages"]
        ]
        actual_aborted = [int(item["page_order"]) for item in progress["aborted_pages"]]
        expected_aborted = [
            int(order) for order in self.batch["truth"]["expected_aborted_pages"]
        ]
        actual_skipped = [int(item["page_order"]) for item in progress["skipped_pages"]]
        expected_skipped = [
            int(order) for order in self.batch["truth"]["expected_skipped_pages"]
        ]
        return {
            "page_order_match": self.batch["truth"]["page_orders"]
            == [page["page_order"] for page in self.batch["pages"]],
            "status_match": status_ok,
            "corrected_text_match": text_ok,
            "processed_pages_match": actual_processed == expected_processed,
            "unprocessed_pages_match": actual_unprocessed == expected_unprocessed,
            "aborted_pages_match": actual_aborted == expected_aborted,
            "skipped_pages_match": actual_skipped == expected_skipped,
            "mismatches": mismatches,
        }

    def persisted_status(self) -> dict[str, Any]:
        progress = self.store.get_progress(self.batch["batch_id"])
        return {
            "batch_id": self.batch["batch_id"],
            "current_pair": self._current_pair(),
            "progress": progress,
        }

