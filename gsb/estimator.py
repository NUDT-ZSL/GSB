from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .models import Event, PreparedMeasurement


@dataclass(frozen=True)
class FilterConfig:
    measurement_bias_std_us: float = 4.0
    measurement_delay_std_us: float = 72.0
    stable_bias_variance_per_s: float = 1.8**2
    stable_delay_variance_per_s: float = 22.0**2
    transition_samples: int = 4
    transition_bias_variance: float = 180.0**2
    transition_delay_variance: float = 65.0**2
    switch_bias_variance: float = 620.0**2
    switch_delay_variance: float = 110.0**2
    gap_threshold_us: int = 3_000_000
    max_gap_inflation: float = 40.0
    jump_window: int = 5
    jump_threshold: float = 4.0
    jump_min_abs_us: float = 200.0
    jump_reset_bias_std_us: float = 280.0
    jump_reset_delay_std_us: float = 120.0
    unconverged_min_samples: int = 4
    convergence_bias_std_us: float = 80.0
    confidence_z: float = 1.959963984540054
    event_link_window_us: int = 8_000_000


@dataclass
class FilterState:
    x: np.ndarray
    covariance: np.ndarray
    accepted_sequence_no: int
    last_sequence_no: int
    last_platform_time_us: int
    last_terminal_tx_us: int
    last_path_base_us: float
    last_message_id: str
    segment_id: int
    segment_start_us: int
    samples_since_switch: int
    jump_epoch: int
    jump_count: int
    unconverged_segment_id: int
    unconverged: bool
    settling_remaining: int
    innovations: deque[tuple[float, float, int, str]] = field(
        default_factory=lambda: deque(maxlen=5)
    )

    def to_document(self) -> dict[str, Any]:
        return {
            "x": [float(value).hex() for value in self.x],
            "covariance": [
                [float(value).hex() for value in row] for row in self.covariance
            ],
            "accepted_sequence_no": self.accepted_sequence_no,
            "last_sequence_no": self.last_sequence_no,
            "last_platform_time_us": self.last_platform_time_us,
            "last_terminal_tx_us": self.last_terminal_tx_us,
            "last_path_base_us": float(self.last_path_base_us).hex(),
            "last_message_id": self.last_message_id,
            "segment_id": self.segment_id,
            "segment_start_us": self.segment_start_us,
            "samples_since_switch": self.samples_since_switch,
            "jump_epoch": self.jump_epoch,
            "jump_count": self.jump_count,
            "unconverged_segment_id": self.unconverged_segment_id,
            "unconverged": self.unconverged,
            "settling_remaining": self.settling_remaining,
            "innovations": [list(item) for item in self.innovations],
        }

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> "FilterState":
        return cls(
            x=np.array([float.fromhex(value) for value in document["x"]], dtype=np.float64),
            covariance=np.array(
                [
                    [float.fromhex(value) for value in row]
                    for row in document["covariance"]
                ],
                dtype=np.float64,
            ),
            accepted_sequence_no=int(document["accepted_sequence_no"]),
            last_sequence_no=int(document["last_sequence_no"]),
            last_platform_time_us=int(document["last_platform_time_us"]),
            last_terminal_tx_us=int(document["last_terminal_tx_us"]),
            last_path_base_us=float.fromhex(document["last_path_base_us"]),
            last_message_id=str(document["last_message_id"]),
            segment_id=int(document["segment_id"]),
            segment_start_us=int(document["segment_start_us"]),
            samples_since_switch=int(document["samples_since_switch"]),
            jump_epoch=int(document["jump_epoch"]),
            jump_count=int(document["jump_count"]),
            unconverged_segment_id=int(document["unconverged_segment_id"]),
            unconverged=bool(document["unconverged"]),
            settling_remaining=int(document["settling_remaining"]),
            innovations=deque(
                (
                    (
                        float(item[0]),
                        float(item[1]),
                        int(item[2]),
                        str(item[3]),
                    )
                    for item in document.get("innovations", [])
                ),
                maxlen=5,
            ),
        )


@dataclass
class EstimateRecord:
    terminal_id: str
    sequence_no: int
    message_id: str
    platform_time_us: int
    terminal_tx_us: int
    status: str
    reject_reason: str
    rtt_us: float
    bias_observation_us: float
    one_way_observation_us: float
    bias_est_us: float
    bias_var_us2: float
    one_way_est_us: float
    one_way_var_us2: float
    one_way_ci95_low_us: float
    one_way_ci95_high_us: float
    innovation_bias_us: float
    innovation_delay_us: float
    window_statistic: float
    jump_threshold: float
    jump_detected: bool
    jump_event_id: str
    event_id: str
    segment_id: int
    jump_epoch: int
    unconverged: bool
    unconverged_segment_id: int
    gap_inflation_factor: float
    q_bias_us2: float
    q_delay_us2: float
    path_base_us: float
    route_link_ids: tuple[str, ...]
    state_document: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "terminal_id": self.terminal_id,
            "sequence_no": self.sequence_no,
            "message_id": self.message_id,
            "platform_time_us": self.platform_time_us,
            "terminal_tx_us": self.terminal_tx_us,
            "status": self.status,
            "reject_reason": self.reject_reason,
            "rtt_us": self.rtt_us,
            "bias_observation_us": self.bias_observation_us,
            "one_way_observation_us": self.one_way_observation_us,
            "bias_est_us": self.bias_est_us,
            "bias_var_us2": self.bias_var_us2,
            "one_way_est_us": self.one_way_est_us,
            "one_way_var_us2": self.one_way_var_us2,
            "one_way_ci95_low_us": self.one_way_ci95_low_us,
            "one_way_ci95_high_us": self.one_way_ci95_high_us,
            "innovation_bias_us": self.innovation_bias_us,
            "innovation_delay_us": self.innovation_delay_us,
            "window_statistic": self.window_statistic,
            "jump_threshold": self.jump_threshold,
            "jump_detected": self.jump_detected,
            "jump_event_id": self.jump_event_id,
            "event_id": self.event_id,
            "segment_id": self.segment_id,
            "jump_epoch": self.jump_epoch,
            "unconverged": self.unconverged,
            "unconverged_segment_id": self.unconverged_segment_id,
            "gap_inflation_factor": self.gap_inflation_factor,
            "q_bias_us2": self.q_bias_us2,
            "q_delay_us2": self.q_delay_us2,
            "path_base_us": self.path_base_us,
            "route_link_ids": list(self.route_link_ids),
            "state": json.loads(self.state_document) if self.state_document else None,
        }


class TerminalFilter:
    def __init__(self, config: FilterConfig | None = None):
        self.config = config or FilterConfig()

    def initial_state(self) -> None:
        return None

    def initialize(self, sample: PreparedMeasurement) -> FilterState:
        bias_var = max(
            (self.config.measurement_bias_std_us * 2.5) ** 2,
            (sample.bias_observation_us * 0.0 + 20.0) ** 2,
        )
        delay_var = max(
            (self.config.measurement_delay_std_us * 2.0) ** 2,
            (sample.route.baseline_us * 0.04) ** 2,
        )
        state = FilterState(
            x=np.array(
                [sample.bias_observation_us, sample.one_way_observation_us],
                dtype=np.float64,
            ),
            covariance=np.diag(
                np.array([bias_var, delay_var], dtype=np.float64)
            ),
            accepted_sequence_no=1,
            last_sequence_no=sample.sequence_no,
            last_platform_time_us=sample.platform_time_us,
            last_terminal_tx_us=sample.raw.t1_terminal_tx_us,
            last_path_base_us=sample.route.baseline_us,
            last_message_id=sample.raw.message_id,
            segment_id=0,
            segment_start_us=sample.platform_time_us,
            samples_since_switch=10_000,
            jump_epoch=0,
            jump_count=0,
            unconverged_segment_id=0,
            unconverged=False,
            settling_remaining=0,
            innovations=deque(maxlen=self.config.jump_window),
        )
        return state

    def process(
        self,
        sample: PreparedMeasurement,
        previous: FilterState | None,
        terminal_events: list[Event],
    ) -> tuple[FilterState, EstimateRecord]:
        if previous is None:
            if sample.rtt_us <= 0.0 or sample.rtt_us > sample.rtt_cap_us:
                placeholder = FilterState(
                    x=np.zeros(2, dtype=np.float64),
                    covariance=np.zeros((2, 2), dtype=np.float64),
                    accepted_sequence_no=0,
                    last_sequence_no=sample.sequence_no,
                    last_platform_time_us=0,
                    last_terminal_tx_us=0,
                    last_path_base_us=sample.route.baseline_us,
                    last_message_id="",
                    segment_id=0,
                    segment_start_us=0,
                    samples_since_switch=10_000,
                    jump_epoch=0,
                    jump_count=0,
                    unconverged_segment_id=0,
                    unconverged=False,
                    settling_remaining=0,
                    innovations=deque(maxlen=self.config.jump_window),
                )
                record = self._record_from_state(
                    sample=sample,
                    state=placeholder,
                    status="rejected",
                    reject_reason=(
                        "non_positive_rtt"
                        if sample.rtt_us <= 0.0
                        else "one_way_exceeds_twice_baseline"
                    ),
                    innovation_bias=0.0,
                    innovation_delay=0.0,
                    window_statistic=0.0,
                    jump_detected=False,
                    jump_event_id="",
                    event_id=self._latest_event_id(sample.platform_time_us, terminal_events),
                    gap_factor=1.0,
                    q_bias=0.0,
                    q_delay=0.0,
                )
                record.state_document = ""
                return previous, record
            state = self.initialize(sample)
            return state, self._record_from_state(
                sample=sample,
                state=state,
                status="accepted",
                reject_reason="",
                innovation_bias=0.0,
                innovation_delay=0.0,
                window_statistic=0.0,
                jump_detected=False,
                jump_event_id="",
                event_id=self._latest_event_id(sample.platform_time_us, terminal_events),
                gap_factor=1.0,
                q_bias=0.0,
                q_delay=0.0,
            )

        if sample.rtt_us <= 0.0:
            return previous, self._record_from_state(
                sample=sample,
                state=previous,
                status="rejected",
                reject_reason="non_positive_rtt",
                innovation_bias=0.0,
                innovation_delay=0.0,
                window_statistic=0.0,
                jump_detected=False,
                jump_event_id="",
                event_id=self._latest_event_id(sample.platform_time_us, terminal_events),
                gap_factor=1.0,
                q_bias=0.0,
                q_delay=0.0,
            )
        if sample.rtt_us > sample.rtt_cap_us:
            return previous, self._record_from_state(
                sample=sample,
                state=previous,
                status="rejected",
                reject_reason="one_way_exceeds_twice_baseline",
                innovation_bias=0.0,
                innovation_delay=0.0,
                window_statistic=0.0,
                jump_detected=False,
                jump_event_id="",
                event_id=self._latest_event_id(sample.platform_time_us, terminal_events),
                gap_factor=1.0,
                q_bias=0.0,
                q_delay=0.0,
            )

        state = FilterState.from_document(previous.to_document())
        dt_us = max(1, sample.platform_time_us - state.last_platform_time_us)
        dt_s = dt_us / 1_000_000.0
        gap_factor = 1.0
        if dt_us > self.config.gap_threshold_us:
            gap_factor = min(
                self.config.max_gap_inflation,
                dt_us / self.config.gap_threshold_us,
            )
            state.covariance = state.covariance * gap_factor

        events_in_gap = [
            event
            for event in terminal_events
            if state.last_platform_time_us < event.time_us <= sample.platform_time_us
        ]
        q_bias, q_delay = self._process_noise(dt_s, state.samples_since_switch)
        event_id = ""
        if events_in_gap:
            event_id = events_in_gap[-1].event_id
            for _event in events_in_gap:
                state.segment_id += 1
                q_bias += self.config.switch_bias_variance
                base_change = sample.route.baseline_us - state.last_path_base_us
                q_delay += self.config.switch_delay_variance + (0.03 * abs(base_change)) ** 2
            state.segment_start_us = events_in_gap[-1].time_us
            state.samples_since_switch = 0

        delta_base = sample.route.baseline_us - state.last_path_base_us
        if abs(delta_base) > 0.5:
            state.x[1] += delta_base
            q_delay += (0.035 * abs(delta_base)) ** 2

        predicted_covariance = state.covariance + np.diag(
            np.array([q_bias, q_delay], dtype=np.float64)
        )
        predicted_x = state.x.copy()
        observations = np.array(
            [sample.bias_observation_us, sample.one_way_observation_us],
            dtype=np.float64,
        )
        measurement_variance = np.array(
            [
                self.config.measurement_bias_std_us**2,
                self.config.measurement_delay_std_us**2,
            ],
            dtype=np.float64,
        )

        innovation = np.zeros(2, dtype=np.float64)
        innovation_variance = np.zeros(2, dtype=np.float64)
        for index in range(2):
            innovation[index] = observations[index] - predicted_x[index]
            innovation_variance[index] = predicted_covariance[index, index] + measurement_variance[index]
            gain = predicted_covariance[:, index] / innovation_variance[index]
            predicted_x = predicted_x + gain * innovation[index]
            identity = np.eye(2, dtype=np.float64)
            outer = np.outer(gain, np.eye(2, dtype=np.float64)[index])
            predicted_covariance = (
                (identity - outer) @ predicted_covariance @ (identity - outer).T
                + np.outer(gain, gain) * measurement_variance[index]
            )
            predicted_covariance = (predicted_covariance + predicted_covariance.T) / 2.0

        delay_normalized_innovation = abs(innovation[1]) / math.sqrt(
            max(innovation_variance[1], 1e-12)
        )
        if (
            delay_normalized_innovation > 4.0
            and abs(innovation[1]) >= 250.0
        ):
            predicted_x[1] = observations[1]
            predicted_covariance[1, 1] = measurement_variance[1]
            predicted_covariance[0, 1] = 0.0
            predicted_covariance[1, 0] = 0.0

        state.innovations.append(
            (
                float(innovation[0]),
                math.sqrt(max(innovation_variance[0], 1e-12)),
                sample.platform_time_us,
                sample.raw.message_id,
            )
        )
        window_statistic = self._window_statistic(state, sample)
        jump_detected = False
        jump_event_id = ""
        if (
            window_statistic >= self.config.jump_threshold
            and self._window_abs_mean(state) >= self.config.jump_min_abs_us
            and state.last_platform_time_us > 0
        ):
            jump_detected = True
            jump_event_id = self._associated_event_id(
                sample.platform_time_us, terminal_events
            )
            predicted_x[0] = observations[0]
            predicted_covariance[0, 0] = self.config.jump_reset_bias_std_us**2
            predicted_covariance[1, 1] = max(
                predicted_covariance[1, 1],
                self.config.jump_reset_delay_std_us**2,
            )
            predicted_covariance[0, 1] = 0.0
            predicted_covariance[1, 0] = 0.0
            state.segment_id += 1
            state.segment_start_us = sample.platform_time_us
            state.jump_epoch += 1
            state.jump_count += 1
            state.unconverged_segment_id = state.jump_epoch
            state.unconverged = True
            state.settling_remaining = self.config.unconverged_min_samples
            state.innovations.clear()
        elif state.settling_remaining > 0:
            state.settling_remaining -= 1
            state.unconverged = True
        elif state.unconverged:
            if math.sqrt(max(predicted_covariance[0, 0], 0.0)) <= self.config.convergence_bias_std_us:
                state.unconverged = False
            else:
                state.unconverged = True

        state.x = predicted_x
        state.covariance = predicted_covariance
        state.accepted_sequence_no += 1
        state.last_sequence_no = sample.sequence_no
        state.last_platform_time_us = sample.platform_time_us
        state.last_terminal_tx_us = sample.raw.t1_terminal_tx_us
        state.last_path_base_us = sample.route.baseline_us
        state.last_message_id = sample.raw.message_id
        state.samples_since_switch += 1
        record = self._record_from_state(
            sample=sample,
            state=state,
            status="accepted",
            reject_reason="",
            innovation_bias=float(innovation[0]),
            innovation_delay=float(innovation[1]),
            window_statistic=window_statistic,
            jump_detected=jump_detected,
            jump_event_id=jump_event_id,
            event_id=event_id,
            gap_factor=gap_factor,
            q_bias=q_bias,
            q_delay=q_delay,
        )
        return state, record

    def _process_noise(self, dt_s: float, samples_since_switch: int) -> tuple[float, float]:
        if samples_since_switch < self.config.transition_samples:
            return (
                self.config.transition_bias_variance,
                self.config.transition_delay_variance,
            )
        return (
            self.config.stable_bias_variance_per_s * dt_s,
            self.config.stable_delay_variance_per_s * dt_s,
        )

    def _window_statistic(
        self, state: FilterState, sample: PreparedMeasurement
    ) -> float:
        if len(state.innovations) < 2:
            return 0.0
        normalized = [item[0] / item[1] for item in state.innovations]
        return max(abs(value) for value in normalized)

    def _window_abs_mean(self, state: FilterState) -> float:
        if not state.innovations:
            return 0.0
        return abs(float(np.mean([item[0] for item in state.innovations])))

    def _associated_event_id(self, time_us: int, events: list[Event]) -> str:
        candidates = [
            event
            for event in events
            if event.time_us <= time_us
            and time_us - event.time_us <= self.config.event_link_window_us
        ]
        if not candidates:
            return ""
        return max(candidates, key=lambda item: (item.time_us, item.event_id)).event_id

    def _latest_event_id(self, time_us: int, events: list[Event]) -> str:
        candidates = [event for event in events if event.time_us <= time_us]
        if not candidates:
            return ""
        return max(candidates, key=lambda item: (item.time_us, item.event_id)).event_id

    def _record_from_state(
        self,
        sample: PreparedMeasurement,
        state: FilterState,
        status: str,
        reject_reason: str,
        innovation_bias: float,
        innovation_delay: float,
        window_statistic: float,
        jump_detected: bool,
        jump_event_id: str,
        event_id: str,
        gap_factor: float,
        q_bias: float,
        q_delay: float,
    ) -> EstimateRecord:
        delay_std = math.sqrt(max(float(state.covariance[1, 1]), 0.0))
        ci_half = self.config.confidence_z * delay_std
        one_way = float(state.x[1])
        return EstimateRecord(
            terminal_id=sample.raw.terminal_id,
            sequence_no=sample.sequence_no,
            message_id=sample.raw.message_id,
            platform_time_us=sample.platform_time_us,
            terminal_tx_us=sample.raw.t1_terminal_tx_us,
            status=status,
            reject_reason=reject_reason,
            rtt_us=float(sample.rtt_us),
            bias_observation_us=float(sample.bias_observation_us),
            one_way_observation_us=float(sample.one_way_observation_us),
            bias_est_us=float(state.x[0]),
            bias_var_us2=float(state.covariance[0, 0]),
            one_way_est_us=one_way,
            one_way_var_us2=float(state.covariance[1, 1]),
            one_way_ci95_low_us=one_way - ci_half,
            one_way_ci95_high_us=one_way + ci_half,
            innovation_bias_us=innovation_bias,
            innovation_delay_us=innovation_delay,
            window_statistic=window_statistic,
            jump_threshold=self.config.jump_threshold,
            jump_detected=jump_detected,
            jump_event_id=jump_event_id,
            event_id=event_id,
            segment_id=state.segment_id,
            jump_epoch=state.jump_epoch,
            unconverged=state.unconverged,
            unconverged_segment_id=state.unconverged_segment_id,
            gap_inflation_factor=float(gap_factor),
            q_bias_us2=float(q_bias),
            q_delay_us2=float(q_delay),
            path_base_us=float(sample.route.baseline_us),
            route_link_ids=sample.route.link_ids,
            state_document=json.dumps(
                state.to_document(),
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ),
        )
