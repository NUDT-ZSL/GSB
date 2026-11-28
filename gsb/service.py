from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .analyzer import analyze_links
from .estimator import FilterState, TerminalFilter
from .loader import load_project
from .models import (
    Event,
    PreparedMeasurement,
    ProjectDataset,
    RawMeasurement,
    StructuralError,
)
from .storage import Storage


MEASUREMENT_INTEGER_FIELDS = (
    "t1_terminal_tx_us",
    "t2_platform_rx_us",
    "t3_platform_tx_us",
    "t4_terminal_rx_us",
)


class NetworkService:
    def __init__(
        self,
        project_dir: str | Path,
        db_path: str | Path,
        filter_config: Any | None = None,
        auto_process: bool = True,
    ):
        self.dataset: ProjectDataset = load_project(project_dir)
        self.storage = Storage(db_path)
        self.filter = TerminalFilter(filter_config)
        self.last_resume: dict[str, Any] | None = None
        self._terminal_map = self.dataset.terminal_map()
        self._initialize(auto_process=auto_process)

    def _initialize(self, auto_process: bool = True) -> None:
        if not self.storage.is_initialized():
            self.storage.seed(self.dataset)
            if auto_process:
                self.process_pending(batch_type="initial")
                self.recompute_anomalies()
            return
        stored_fingerprint = self.storage.get_meta("dataset_fingerprint")
        if stored_fingerprint != self.dataset.fingerprint:
            raise ValueError(
                "database belongs to a different project: "
                f"stored={stored_fingerprint} current={self.dataset.fingerprint}"
            )
        if auto_process and self.storage.get_measurements(processed=0):
            self.last_resume = self.resume(auto=True)
        self.recompute_anomalies()

    def close(self) -> None:
        self.storage.close()

    def process_pending(
        self,
        batch_type: str = "resume",
        terminal_ids: list[str] | None = None,
        limit_per_terminal: int | None = None,
    ) -> dict[str, Any]:
        pending = self.storage.get_measurements(processed=0)
        if terminal_ids is not None:
            selected = set(terminal_ids)
            pending = [item for item in pending if item.raw.terminal_id in selected]
        grouped: dict[str, list[PreparedMeasurement]] = defaultdict(list)
        for item in pending:
            grouped[item.raw.terminal_id].append(item)
        checkpoints: dict[str, Any] = {}
        processed_counts: dict[str, int] = {}
        accepted_counts: dict[str, int] = {}
        rejected_counts: dict[str, int] = {}
        for terminal_id in sorted(grouped):
            runtime = self.storage.get_runtime(terminal_id)
            checkpoints[terminal_id] = self._checkpoint_document(terminal_id, runtime)
            state_document = self.storage.get_state_checkpoint(terminal_id)
            state = (
                FilterState.from_document(state_document)
                if state_document is not None
                else None
            )
            events = self.storage.get_events(terminal_id)
            accepted = 0
            rejected = 0
            pending_for_terminal = grouped[terminal_id]
            if limit_per_terminal is not None:
                pending_for_terminal = pending_for_terminal[:limit_per_terminal]
            for sample in pending_for_terminal:
                state, record = self.filter.process(sample, state, events)
                self.storage.save_estimate(record)
                if record.status == "accepted":
                    accepted += 1
                else:
                    rejected += 1
            processed_counts[terminal_id] = accepted + rejected
            accepted_counts[terminal_id] = accepted
            rejected_counts[terminal_id] = rejected
        summary = {
            "batch_type": batch_type,
            "terminals": sorted(grouped),
            "processed_measurements": sum(processed_counts.values()),
            "accepted_measurements": sum(accepted_counts.values()),
            "rejected_measurements": sum(rejected_counts.values()),
            "processed_by_terminal": processed_counts,
            "accepted_by_terminal": accepted_counts,
            "rejected_by_terminal": rejected_counts,
            "continuation_points": checkpoints,
        }
        self.storage.add_batch(batch_type, summary)
        return summary

    def resume(self, auto: bool = False) -> dict[str, Any]:
        result = self.process_pending(batch_type="auto_resume" if auto else "resume")
        anomalies = self.recompute_anomalies()
        result["anomaly_count"] = len(anomalies)
        result["continuation_policy"] = (
            "Each terminal continues from its last persisted accepted filter-state "
            "snapshot; no earlier estimate is recomputed."
        )
        return result

    def _checkpoint_document(
        self,
        terminal_id: str,
        runtime: Any,
    ) -> dict[str, Any]:
        if runtime is None:
            return {
                "terminal_id": terminal_id,
                "continuation": "fresh_start",
                "last_processed_sequence_no": 0,
                "last_accepted_sequence_no": 0,
                "last_platform_time_us": None,
                "last_message_id": "",
            }
        state_document = (
            None if runtime["state_json"] in (None, "") else True
        )
        return {
            "terminal_id": terminal_id,
            "continuation": (
                "filter_state_snapshot" if state_document else "no_accepted_state"
            ),
            "last_processed_sequence_no": int(runtime["last_processed_sequence_no"]),
            "last_accepted_sequence_no": int(runtime["last_accepted_sequence_no"]),
            "last_platform_time_us": runtime["last_platform_time_us"],
            "last_message_id": str(runtime["last_message_id"]),
        }

    def recompute_anomalies(self) -> list[dict[str, Any]]:
        generation = int(self.storage.get_meta("anomaly_generation") or "0") + 1
        self.storage.set_meta("anomaly_generation", str(generation))
        anomalies = analyze_links(self.storage)
        self.storage.replace_anomalies(generation, anomalies)
        return anomalies

    def ingest_measurements(
        self,
        documents: list[dict[str, Any]],
        process: bool = False,
    ) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        accepted: list[str] = []
        accepted_terminal_ids: set[str] = set()
        input_line = self.storage.max_input_line() + 1
        for document in documents:
            try:
                raw = self._parse_raw_measurement(document, input_line)
            except (KeyError, TypeError, ValueError) as exc:
                error = StructuralError(
                    message_id=str(document.get("message_id", "")),
                    terminal_id=str(document.get("terminal_id", "")),
                    input_line=input_line,
                    error_code="invalid_measurement",
                    detail=str(exc),
                    raw=document,
                )
                self.storage.add_structural_error(error)
                errors.append(self._error_document(error))
                input_line += 1
                continue
            terminal = self._terminal_map.get(raw.terminal_id)
            error: StructuralError | None = None
            if terminal is None:
                error = StructuralError(
                    raw.message_id,
                    raw.terminal_id,
                    input_line,
                    "unknown_terminal",
                    f"terminal {raw.terminal_id} is not registered",
                    raw.raw,
                )
            elif raw.access_point_id not in terminal.serving_access_point_ids:
                error = StructuralError(
                    raw.message_id,
                    raw.terminal_id,
                    input_line,
                    "unknown_access_point",
                    f"access point {raw.access_point_id} is not registered for {raw.terminal_id}",
                    raw.raw,
                )
            elif self.storage.has_terminal_rx_clock(raw.terminal_id, raw.t4_terminal_rx_us):
                error = StructuralError(
                    raw.message_id,
                    raw.terminal_id,
                    input_line,
                    "duplicate_terminal_rx",
                    f"terminal receive clock {raw.t4_terminal_rx_us} already exists",
                    raw.raw,
                )
            else:
                previous_tx = self.storage.last_terminal_tx_clock(raw.terminal_id)
                if previous_tx is not None and raw.t1_terminal_tx_us < previous_tx:
                    error = StructuralError(
                        raw.message_id,
                        raw.terminal_id,
                        input_line,
                        "terminal_clock_regression",
                        f"t1 {raw.t1_terminal_tx_us} is earlier than latest t1 {previous_tx}",
                        raw.raw,
                    )
            if error is not None:
                self.storage.add_structural_error(error)
                errors.append(self._error_document(error))
                input_line += 1
                continue
            try:
                route = self.dataset.topology.route_for(
                    raw.terminal_id, raw.access_point_id
                )
            except KeyError as exc:
                error = StructuralError(
                    raw.message_id,
                    raw.terminal_id,
                    input_line,
                    "unroutable_access_point",
                    str(exc),
                    raw.raw,
                )
                self.storage.add_structural_error(error)
                errors.append(self._error_document(error))
                input_line += 1
                continue
            rtt = float(
                (raw.t4_terminal_rx_us - raw.t1_terminal_tx_us)
                - (raw.t3_platform_tx_us - raw.t2_platform_rx_us)
            )
            prepared = PreparedMeasurement(
                raw=raw,
                platform_time_us=int(
                    (raw.t2_platform_rx_us + raw.t3_platform_tx_us) // 2
                ),
                rtt_us=rtt,
                bias_observation_us=float(
                    (
                        (raw.t4_terminal_rx_us - raw.t3_platform_tx_us)
                        - (raw.t2_platform_rx_us - raw.t1_terminal_tx_us)
                    )
                    / 2.0
                ),
                one_way_observation_us=rtt / 2.0,
                rtt_cap_us=4.0 * route.baseline_us,
                route=route,
                sequence_no=self.storage.next_sequence_no(raw.terminal_id),
            )
            self.storage.add_measurement(prepared)
            accepted.append(raw.message_id)
            accepted_terminal_ids.add(raw.terminal_id)
            input_line += 1
        result = {
            "accepted_measurement_ids": accepted,
            "errors": errors,
            "accepted_count": len(accepted),
            "error_count": len(errors),
        }
        if process and accepted:
            result["processing"] = self.resume()
        return result

    def _parse_raw_measurement(
        self,
        document: dict[str, Any],
        input_line: int,
    ) -> RawMeasurement:
        for field in (
            "message_id",
            "terminal_id",
            "access_point_id",
            *MEASUREMENT_INTEGER_FIELDS,
        ):
            if field not in document:
                raise KeyError(f"missing field {field}")
        for field in MEASUREMENT_INTEGER_FIELDS:
            if isinstance(document[field], bool) or not isinstance(document[field], int):
                raise ValueError(f"{field} must be an integer microsecond timestamp")
        return RawMeasurement(
            message_id=str(document["message_id"]),
            terminal_id=str(document["terminal_id"]),
            access_point_id=str(document["access_point_id"]),
            t1_terminal_tx_us=document["t1_terminal_tx_us"],
            t2_platform_rx_us=document["t2_platform_rx_us"],
            t3_platform_tx_us=document["t3_platform_tx_us"],
            t4_terminal_rx_us=document["t4_terminal_rx_us"],
            input_line=input_line,
            raw=document,
        )

    def _error_document(self, error: StructuralError) -> dict[str, Any]:
        return {
            "message_id": error.message_id,
            "terminal_id": error.terminal_id,
            "input_line": error.input_line,
            "error_code": error.error_code,
            "detail": error.detail,
        }

    def add_event(
        self,
        event_type: str,
        terminal_id: str,
        time_us: int,
        from_access_point_id: str,
        to_access_point_id: str,
        affected_link_ids: list[str] | None = None,
        reason: str = "",
        event_id: str | None = None,
    ) -> dict[str, Any]:
        terminal = self._terminal_map.get(terminal_id)
        if terminal is None:
            raise ValueError(f"unknown terminal {terminal_id}")
        if from_access_point_id not in terminal.serving_access_point_ids:
            raise ValueError(f"from access point {from_access_point_id} is not registered")
        if to_access_point_id not in terminal.serving_access_point_ids:
            raise ValueError(f"to access point {to_access_point_id} is not registered")
        existing_events = self.storage.get_events()
        existing_ids = {event.event_id for event in existing_events}
        resolved_id = event_id or f"EVT-API-{len(existing_events) + 1:04d}"
        if resolved_id in existing_ids:
            raise ValueError(f"event id {resolved_id} already exists")
        links = (
            list(affected_link_ids)
            if affected_link_ids is not None
            else [
                link_id
                for link_id in self.dataset.topology.links
                if link_id.startswith(f"WL-{terminal_id}-")
                and (
                    link_id.endswith(f"-{from_access_point_id}")
                    or link_id.endswith(f"-{to_access_point_id}")
                )
            ]
        )
        event = Event(
            event_id=resolved_id,
            event_type=event_type,
            terminal_id=terminal_id,
            time_us=int(time_us),
            from_access_point_id=from_access_point_id,
            to_access_point_id=to_access_point_id,
            affected_link_ids=tuple(links),
            reason=reason,
            source="api",
        )
        self.storage.add_event(event)
        affected = self._affected_terminals(event)
        diffs: list[dict[str, Any]] = []
        for affected_terminal in affected:
            diffs.append(self._recompute_terminal_from_event(affected_terminal, event))
        anomalies = self.recompute_anomalies()
        summary = {
            "event": {
                "event_id": event.event_id,
                "event_type": event.event_type,
                "terminal_id": event.terminal_id,
                "time_us": event.time_us,
                "from_access_point_id": event.from_access_point_id,
                "to_access_point_id": event.to_access_point_id,
                "affected_link_ids": list(event.affected_link_ids),
            },
            "recomputed_terminals": sorted(affected),
            "differences": diffs,
            "anomaly_count": len(anomalies),
        }
        self.storage.add_batch("incremental_event", summary)
        return summary

    def _affected_terminals(self, event: Event) -> list[str]:
        terminals = {event.terminal_id}
        link_set = set(event.affected_link_ids)
        if link_set:
            for estimate in self.storage.get_estimates(include_rejected=False):
                if link_set.intersection(estimate["route_link_ids"]):
                    terminals.add(str(estimate["terminal_id"]))
        return sorted(terminals)

    def _recompute_terminal_from_event(
        self,
        terminal_id: str,
        event: Event,
    ) -> dict[str, Any]:
        measurements = self.storage.get_measurements(terminal_id=terminal_id)
        candidates = [
            item
            for item in measurements
            if item.platform_time_us >= event.time_us
        ]
        old_rows = [
            row
            for row in self.storage.get_estimates(terminal_id=terminal_id)
            if row["platform_time_us"] >= event.time_us
        ]
        if not candidates:
            return {
                "terminal_id": terminal_id,
                "restart_sequence_no": None,
                "recomputed_measurements": 0,
                "changed_measurements": 0,
                "max_abs_bias_change_us": 0.0,
                "max_abs_one_way_change_us": 0.0,
                "mean_abs_bias_change_us": 0.0,
                "mean_abs_one_way_change_us": 0.0,
                "comparison_note": "event is later than all existing measurements",
            }
        restart_sequence = candidates[0].sequence_no
        previous = self.storage.get_estimate_before(
            terminal_id, restart_sequence, accepted_only=True
        )
        continuation = (
            {
                "sequence_no": int(previous["sequence_no"]),
                "message_id": str(previous["message_id"]),
                "platform_time_us": int(previous["platform_time_us"]),
            }
            if previous is not None
            else None
        )
        self.storage.delete_estimates_from(terminal_id, restart_sequence)
        self.process_pending(
            batch_type="incremental_event_terminal",
            terminal_ids=[terminal_id],
        )
        new_rows = [
            row
            for row in self.storage.get_estimates(terminal_id=terminal_id)
            if row["platform_time_us"] >= event.time_us
        ]
        old_by_message = {
            row["message_id"]: row
            for row in old_rows
            if row["status"] == "accepted"
        }
        new_by_message = {
            row["message_id"]: row
            for row in new_rows
            if row["status"] == "accepted"
        }
        common = sorted(set(old_by_message).intersection(new_by_message))
        bias_deltas = [
            abs(
                float(new_by_message[message_id]["bias_est_us"])
                - float(old_by_message[message_id]["bias_est_us"])
            )
            for message_id in common
        ]
        delay_deltas = [
            abs(
                float(new_by_message[message_id]["one_way_est_us"])
                - float(old_by_message[message_id]["one_way_est_us"])
            )
            for message_id in common
        ]
        changed = sum(
            1
            for bias_delta, delay_delta in zip(bias_deltas, delay_deltas)
            if bias_delta > 1e-9 or delay_delta > 1e-9
        )
        return {
            "terminal_id": terminal_id,
            "restart_sequence_no": restart_sequence,
            "continuation_point": continuation,
            "recomputed_measurements": len(new_rows),
            "compared_measurements": len(common),
            "changed_measurements": changed,
            "max_abs_bias_change_us": max(bias_deltas, default=0.0),
            "max_abs_one_way_change_us": max(delay_deltas, default=0.0),
            "mean_abs_bias_change_us": (
                float(sum(bias_deltas) / len(bias_deltas)) if bias_deltas else 0.0
            ),
            "mean_abs_one_way_change_us": (
                float(sum(delay_deltas) / len(delay_deltas)) if delay_deltas else 0.0
            ),
        }

    def bias_series(
        self,
        terminal_id: str,
        start_us: int | None = None,
        end_us: int | None = None,
        include_rejected: bool = False,
    ) -> dict[str, Any]:
        rows = self.storage.get_estimates(
            terminal_id=terminal_id,
            start_us=start_us,
            end_us=end_us,
            include_rejected=include_rejected,
        )
        points = [
            {
                "message_id": row["message_id"],
                "sequence_no": row["sequence_no"],
                "platform_time_us": row["platform_time_us"],
                "terminal_tx_us": row["terminal_tx_us"],
                "status": row["status"],
                "bias_est_us": row["bias_est_us"],
                "bias_std_us": math.sqrt(max(row["bias_var_us2"], 0.0)),
                "bias_ci95_low_us": row["bias_est_us"]
                - self.filter.config.confidence_z
                * math.sqrt(max(row["bias_var_us2"], 0.0)),
                "bias_ci95_high_us": row["bias_est_us"]
                + self.filter.config.confidence_z
                * math.sqrt(max(row["bias_var_us2"], 0.0)),
                "one_way_est_us": row["one_way_est_us"],
                "one_way_std_us": math.sqrt(max(row["one_way_var_us2"], 0.0)),
                "one_way_ci95_low_us": row["one_way_ci95_low_us"],
                "one_way_ci95_high_us": row["one_way_ci95_high_us"],
                "jump_detected": row["jump_detected"],
                "jump_event_id": row["jump_event_id"],
                "segment_id": row["segment_id"],
                "unconverged": row["unconverged"],
                "reject_reason": row["reject_reason"],
            }
            for row in rows
        ]
        return {
            "terminal_id": terminal_id,
            "start_us": start_us,
            "end_us": end_us,
            "count": len(points),
            "points": points,
        }

    def replay(
        self,
        terminal_id: str,
        start_us: int | None = None,
        end_us: int | None = None,
        include_truth: bool = False,
    ) -> dict[str, Any]:
        estimates = self.storage.get_estimates(
            terminal_id=terminal_id,
            start_us=start_us,
            end_us=end_us,
            include_rejected=True,
        )
        measurements = {
            item.raw.message_id: item
            for item in self.storage.get_measurements(terminal_id=terminal_id)
        }
        truth = {
            item.message_id: item
            for item in self.dataset.ground_truth
            if item.terminal_id == terminal_id
        }
        points = []
        for row in estimates:
            sample = measurements.get(row["message_id"])
            point = dict(row)
            point["state"] = None
            if sample is not None:
                point.update(
                    {
                        "access_point_id": sample.raw.access_point_id,
                        "t1_terminal_tx_us": sample.raw.t1_terminal_tx_us,
                        "t2_platform_rx_us": sample.raw.t2_platform_rx_us,
                        "t3_platform_tx_us": sample.raw.t3_platform_tx_us,
                        "t4_terminal_rx_us": sample.raw.t4_terminal_rx_us,
                    }
                )
            truth_item = truth.get(row["message_id"])
            if include_truth and truth_item is not None:
                point["truth"] = {
                    "bias_us": truth_item.true_bias_us,
                    "one_way_us": truth_item.true_one_way_us,
                    "path_baseline_us": truth_item.path_baseline_us,
                    "injected_outlier": truth_item.injected_outlier,
                    "outlier_kind": truth_item.outlier_kind,
                    "clock_event_id": truth_item.clock_event_id,
                    "transient_kind": truth_item.transient_kind,
                }
                if row["status"] == "accepted":
                    point["truth"]["bias_error_us"] = (
                        row["bias_est_us"] - truth_item.true_bias_us
                    )
                    point["truth"]["one_way_error_us"] = (
                        row["one_way_est_us"] - truth_item.true_one_way_us
                    )
            points.append(point)
        return {
            "terminal_id": terminal_id,
            "count": len(points),
            "points": points,
        }

    def checkpoint(self, terminal_id: str) -> dict[str, Any]:
        runtime = self.storage.get_runtime(terminal_id)
        return {
            "terminal_id": terminal_id,
            "checkpoint": self._checkpoint_document(terminal_id, runtime),
            "state_json": None if runtime is None else json_load_or_none(runtime["state_json"]),
        }

    def segments(self, terminal_id: str) -> dict[str, Any]:
        rows = self.storage.get_estimates(
            terminal_id=terminal_id,
            include_rejected=False,
        )
        grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            grouped[int(row["jump_epoch"])].append(row)
        segments = []
        for jump_epoch in sorted(grouped):
            group = grouped[jump_epoch]
            events = sorted(
                {
                    str(row["event_id"])
                    for row in group
                    if row["event_id"]
                }
            )
            jump_rows = [row for row in group if row["jump_detected"]]
            first = group[0]
            last = group[-1]
            segments.append(
                {
                    "jump_epoch": jump_epoch,
                    "start_sequence_no": first["sequence_no"],
                    "end_sequence_no": last["sequence_no"],
                    "start_us": first["platform_time_us"],
                    "end_us": last["platform_time_us"],
                    "sample_count": len(group),
                    "event_ids": events,
                    "jump_event_id": (
                        jump_rows[0]["jump_event_id"] if jump_rows else ""
                    ),
                    "jump_trigger_message_id": (
                        jump_rows[0]["message_id"] if jump_rows else ""
                    ),
                    "jump_time_us": (
                        jump_rows[0]["platform_time_us"] if jump_rows else None
                    ),
                    "bias_start_us": first["bias_est_us"],
                    "bias_end_us": last["bias_est_us"],
                    "one_way_start_us": first["one_way_est_us"],
                    "one_way_end_us": last["one_way_est_us"],
                    "one_way_ci95_end": [
                        last["one_way_ci95_low_us"],
                        last["one_way_ci95_high_us"],
                    ],
                }
            )
        return {
            "terminal_id": terminal_id,
            "segment_count": len(segments),
            "segments": segments,
        }

    def status(self) -> dict[str, Any]:
        return {
            "project_dir": self.dataset.project_dir,
            "dataset_fingerprint": self.dataset.fingerprint,
            "seed": self.dataset.manifest.get("seed"),
            "terminals": len(self.dataset.terminals),
            "links": len(self.dataset.topology.links),
            "events": len(self.storage.get_events()),
            "measurement_status": self.storage.measurement_counts(),
            "estimates": self.storage.estimate_count(),
            "structural_errors": self.storage.structural_error_count(),
            "anomalies": len(self.storage.get_anomalies()),
            "last_batches": self.storage.get_batches(5),
            "last_resume": self.last_resume,
            "filter_config": self.filter.config.__dict__,
        }


def json_load_or_none(value: Any) -> Any:
    if value in (None, ""):
        return None
    import json

    return json.loads(value)
