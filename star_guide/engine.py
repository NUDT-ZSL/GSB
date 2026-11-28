"""Step-by-step deterministic guidance simulation."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .astronomy import altitude_deg, date_key, parse_date, parse_utc
from .errors import (
    EXIT_MISSING_MEMBERSHIP,
    EXIT_TIME_OUT_OF_RANGE,
    EXIT_UNKNOWN_CONSTELLATION,
    EXIT_TIME_REVERSED,
    GuideError,
    input_error,
)
from .mathutil import angular_distance_deg, round_number, rounded_mapping
from .model import (
    ACTION_WEIGHTS,
    ALERT_GAIN_PER_SECOND,
    ATTENTION_HALF_LIFE_S,
    INTEREST_SCALE,
    MEMORY_GAIN_MULTIPLIER,
    MIN_DWELL_FOR_MEMORY_S,
    PROMPT_BUDGET,
    PROMPT_COOLDOWN_S,
    PROMPT_LEVEL_LABELS_ZH,
    PROMPT_LEVEL_TEXTS,
    PROMPT_THRESHOLD,
    SEASON_LABELS_ZH,
    SEASONS,
    STATE_LABELS_ZH,
    STATE_PROMPTED,
    STATE_UNALERTED,
    STATE_WATCHING,
    SWITCH_HALF_LIFE_S,
    WATCH_THRESHOLD,
)


@dataclass
class EngineResult:
    steps: list[dict[str, Any]]
    state_snapshots: list[dict[str, Any]]
    final_state: dict[str, Any]
    session: dict[str, Any]
    constellation_map: dict[str, dict[str, Any]]
    observed: set[str]
    memory: dict[str, dict[str, Any]]
    prompts: list[dict[str, Any]]
    deferred_prompts: list[dict[str, Any]]
    transitions: list[dict[str, Any]]
    candidates_seen: set[str]
    visibility_history: list[dict[str, Any]]
    stats: dict[str, Any]


def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise input_error(f"{name} must be an object")
    return value


def _require_list(value: Any, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise input_error(f"{name} must be an array")
    return value


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise input_error(f"{name} must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise input_error(f"{name} must be finite")
    return result


def _normalize_catalog(catalog: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    root = _require_mapping(catalog, "catalog")
    raw_constellations = _require_list(root.get("constellations"), "catalog.constellations")
    constellation_map: dict[str, dict[str, Any]] = {}
    for raw in raw_constellations:
        item = _require_mapping(raw, "catalog.constellations[]")
        constellation_id = item.get("id")
        if not isinstance(constellation_id, str) or not constellation_id:
            raise input_error("constellation id must be a non-empty string")
        if constellation_id in constellation_map:
            raise input_error(f"duplicate constellation id: {constellation_id}")
        season = item.get("season")
        if season not in SEASONS:
            raise input_error(f"unknown season for {constellation_id}: {season}")
        strength = _number(item.get("representative_strength"), f"{constellation_id}.representative_strength")
        if not 0.0 <= strength <= 1.0:
            raise input_error(f"{constellation_id}.representative_strength outside [0, 1]")
        ra = _number(item.get("center_ra_deg"), f"{constellation_id}.center_ra_deg") % 360.0
        dec = _number(item.get("center_dec_deg"), f"{constellation_id}.center_dec_deg")
        if not -90.0 <= dec <= 90.0:
            raise input_error(f"{constellation_id}.center_dec_deg outside [-90, 90]")
        constellation_map[constellation_id] = {
            "id": constellation_id,
            "name_zh": str(item.get("name_zh") or constellation_id),
            "season": season,
            "representative_strength": strength,
            "center_ra_deg": ra,
            "center_dec_deg": dec,
        }

    raw_stars = _require_list(root.get("stars"), "catalog.stars")
    stars: list[dict[str, Any]] = []
    star_ids: set[str] = set()
    for raw in raw_stars:
        item = _require_mapping(raw, "catalog.stars[]")
        star_id = item.get("id")
        if not isinstance(star_id, str) or not star_id:
            raise input_error("star id must be a non-empty string")
        if star_id in star_ids:
            raise input_error(f"duplicate star id: {star_id}")
        star_ids.add(star_id)
        membership = item.get("constellation")
        if not isinstance(membership, str) or not membership.strip():
            raise GuideError(
                "E_MISSING_MEMBERSHIP",
                f"star {star_id} has no constellation membership",
                exit_code=EXIT_MISSING_MEMBERSHIP,
                details={"star_id": star_id},
            )
        if membership not in constellation_map:
            raise GuideError(
                "E_UNKNOWN_CONSTELLATION",
                f"star {star_id} references unknown constellation {membership}",
                exit_code=EXIT_UNKNOWN_CONSTELLATION,
                details={"star_id": star_id, "constellation": membership},
            )
        ra = _number(item.get("ra_deg"), f"{star_id}.ra_deg") % 360.0
        dec = _number(item.get("dec_deg"), f"{star_id}.dec_deg")
        if not -90.0 <= dec <= 90.0:
            raise input_error(f"{star_id}.dec_deg outside [-90, 90]")
        stars.append(
            {
                "id": star_id,
                "constellation": membership,
                "ra_deg": ra,
                "dec_deg": dec,
                "mag": _number(item.get("mag"), f"{star_id}.mag"),
            }
        )

    limits = {
        "visible_magnitude_limit": _number(
            root.get("visible_magnitude_limit"), "catalog.visible_magnitude_limit"
        ),
        "minimum_altitude_deg": _number(
            root.get("minimum_altitude_deg"), "catalog.minimum_altitude_deg"
        ),
        "body_association_radius_deg": _number(
            root.get("body_association_radius_deg"), "catalog.body_association_radius_deg"
        ),
    }
    return constellation_map, stars, limits


def _normalize_positions(positions: dict[str, Any]) -> tuple[dict[str, dict[str, dict[str, Any]]], Any, Any]:
    root = _require_mapping(positions, "positions")
    try:
        start = parse_date(str(root.get("date_start")))
        end = parse_date(str(root.get("date_end")))
    except ValueError as exc:
        raise input_error(f"invalid positions date range: {exc}") from exc
    if end < start:
        raise input_error("positions date_end precedes date_start")

    by_date: dict[str, dict[str, dict[str, Any]]] = {}
    for raw_body in _require_list(root.get("bodies"), "positions.bodies"):
        body = _require_mapping(raw_body, "positions.bodies[]")
        body_id = body.get("id")
        if not isinstance(body_id, str) or not body_id:
            raise input_error("body id must be a non-empty string")
        for raw_position in _require_list(body.get("positions"), f"positions.{body_id}"):
            position = _require_mapping(raw_position, f"positions.{body_id}[]")
            current_date = position.get("date")
            if not isinstance(current_date, str):
                raise input_error(f"position date missing for {body_id}")
            if current_date not in by_date:
                by_date[current_date] = {}
            by_date[current_date][body_id] = {
                "id": body_id,
                "name_zh": str(body.get("name_zh") or body_id),
                "ra_deg": _number(position.get("ra_deg"), f"{body_id}.ra_deg") % 360.0,
                "dec_deg": _number(position.get("dec_deg"), f"{body_id}.dec_deg"),
                "magnitude": _number(position.get("magnitude"), f"{body_id}.magnitude"),
            }
    return by_date, start, end


def _normalize_session(interactions_root: dict[str, Any]) -> dict[str, Any]:
    session = _require_mapping(interactions_root.get("session"), "interactions.session")
    season = session.get("season")
    if season not in SEASONS:
        raise input_error(f"unknown session season: {season}")
    latitude = _number(session.get("latitude_deg"), "session.latitude_deg")
    if not -90.0 <= latitude <= 90.0:
        raise input_error("session.latitude_deg outside [-90, 90]")
    longitude = _number(session.get("longitude_deg", 0.0), "session.longitude_deg")
    try:
        observation_time = parse_utc(str(session.get("observation_time_utc")))
    except (TypeError, ValueError) as exc:
        raise input_error(f"invalid session.observation_time_utc: {exc}") from exc
    return {
        "session_id": str(session.get("session_id") or "session"),
        "season": season,
        "latitude_deg": latitude,
        "longitude_deg": longitude,
        "observation_time_utc": observation_time.isoformat(),
        "_observation_datetime": observation_time,
    }


class SessionData:
    """Normalized immutable inputs shared by full and incremental runs."""

    def __init__(self, catalog: dict[str, Any], positions: dict[str, Any], interactions_root: dict[str, Any]) -> None:
        self.constellation_map, self.stars, self.limits = _normalize_catalog(catalog)
        self.positions_by_date, self.positions_start, self.positions_end = _normalize_positions(positions)
        self.session = _normalize_session(interactions_root)
        self.public_session = {
            key: value for key, value in self.session.items() if not key.startswith("_")
        }
        self.interactions = _require_list(interactions_root.get("interactions"), "interactions.interactions")
        if not self.interactions:
            raise input_error("interactions must not be empty")

    def wall_time(self, logical_t_s: float) -> datetime:
        return self.session["_observation_datetime"] + timedelta(seconds=logical_t_s)

    def body_positions(self, wall_time: datetime, step: int) -> dict[str, dict[str, Any]]:
        current_date = date_key(wall_time)
        if current_date < self.positions_start.isoformat() or current_date > self.positions_end.isoformat():
            raise GuideError(
                "E_TIME_OUT_OF_RANGE",
                f"step {step} wall time {current_date} is outside position table "
                f"[{self.positions_start}, {self.positions_end}]",
                exit_code=EXIT_TIME_OUT_OF_RANGE,
                step=step,
                details={
                    "wall_time_utc": wall_time.isoformat(),
                    "date": current_date,
                    "table_start": self.positions_start.isoformat(),
                    "table_end": self.positions_end.isoformat(),
                },
            )
        row = self.positions_by_date.get(current_date)
        if row is None:
            raise GuideError(
                "E_TIME_OUT_OF_RANGE",
                f"position table has no row for {current_date}",
                exit_code=EXIT_TIME_OUT_OF_RANGE,
                step=step,
                details={
                    "date": current_date,
                    "table_start": self.positions_start.isoformat(),
                    "table_end": self.positions_end.isoformat(),
                },
            )
        return row


def _choose_focus(
    interaction: dict[str, Any],
    session: SessionData,
    constellation_map: dict[str, dict[str, Any]],
    step: int,
) -> dict[str, Any]:
    selected = interaction.get("select_constellation")
    if selected not in (None, ""):
        if selected not in constellation_map:
            raise GuideError(
                "E_UNKNOWN_CONSTELLATION",
                f"step {step} selects unknown constellation {selected}",
                exit_code=EXIT_UNKNOWN_CONSTELLATION,
                step=step,
                details={"constellation": selected},
            )
        definition = constellation_map[selected]
        return {
            "constellation": selected,
            "method": "select",
            "star_id": None,
            "angular_distance_deg": None,
            "constellation_name_zh": definition["name_zh"],
        }

    view = _require_mapping(interaction.get("view"), f"interactions[{step}].view")
    ra = _number(view.get("ra_deg"), f"interactions[{step}].view.ra_deg") % 360.0
    dec = _number(view.get("dec_deg"), f"interactions[{step}].view.dec_deg")
    fov = _number(view.get("fov_deg"), f"interactions[{step}].view.fov_deg")
    if fov <= 0.0:
        raise input_error("view.fov_deg must be positive", step=step)
    radius = fov / 2.0
    best: tuple[float, float, str] | None = None
    for star in session.stars:
        if star["mag"] > session.limits["visible_magnitude_limit"]:
            continue
        distance = angular_distance_deg(ra, dec, star["ra_deg"], star["dec_deg"])
        if distance <= radius:
            candidate = (distance, star["mag"], star["id"])
            if best is None or candidate < best:
                best = candidate
    if best is None:
        return {
            "constellation": None,
            "method": "none",
            "star_id": None,
            "angular_distance_deg": None,
            "constellation_name_zh": None,
        }
    distance, _, star_id = best
    star = next(item for item in session.stars if item["id"] == star_id)
    definition = constellation_map[star["constellation"]]
    return {
        "constellation": star["constellation"],
        "method": "nearest_star",
        "star_id": star_id,
        "angular_distance_deg": round_number(distance),
        "constellation_name_zh": definition["name_zh"],
    }


def _visible_bodies_for_constellation(
    constellation: dict[str, Any],
    body_positions: dict[str, dict[str, Any]],
    session: SessionData,
    wall_time: datetime,
) -> list[dict[str, Any]]:
    visible: list[dict[str, Any]] = []
    for body in body_positions.values():
        if body["magnitude"] > session.limits["visible_magnitude_limit"]:
            continue
        body_alt = altitude_deg(
            body["ra_deg"],
            body["dec_deg"],
            session.session["latitude_deg"],
            session.session["longitude_deg"],
            wall_time,
        )
        if body_alt < session.limits["minimum_altitude_deg"]:
            continue
        distance = angular_distance_deg(
            body["ra_deg"],
            body["dec_deg"],
            constellation["center_ra_deg"],
            constellation["center_dec_deg"],
        )
        if distance <= session.limits["body_association_radius_deg"]:
            visible.append(
                {
                    "id": body["id"],
                    "name_zh": body["name_zh"],
                    "altitude_deg": round_number(body_alt),
                    "distance_to_center_deg": round_number(distance),
                    "magnitude": body["magnitude"],
                }
            )
    return sorted(visible, key=lambda item: (item["distance_to_center_deg"], item["id"]))


def evaluate_visibility(
    session: SessionData,
    wall_time: datetime,
    step: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    bodies = session.body_positions(wall_time, step)
    stars_by_constellation: dict[str, list[dict[str, Any]]] = {}
    for star in session.stars:
        stars_by_constellation.setdefault(star["constellation"], []).append(star)

    audit: list[dict[str, Any]] = []
    candidate_ids: list[str] = []
    for constellation_id in sorted(session.constellation_map):
        constellation = session.constellation_map[constellation_id]
        members = stars_by_constellation.get(constellation_id, [])
        center_alt = altitude_deg(
            constellation["center_ra_deg"],
            constellation["center_dec_deg"],
            session.session["latitude_deg"],
            session.session["longitude_deg"],
            wall_time,
        )
        star_checks: list[dict[str, Any]] = []
        visible_star_ids: list[str] = []
        for star in sorted(members, key=lambda item: (item["mag"], item["id"])):
            star_alt = altitude_deg(
                star["ra_deg"],
                star["dec_deg"],
                session.session["latitude_deg"],
                session.session["longitude_deg"],
                wall_time,
            )
            magnitude_visible = star["mag"] <= session.limits["visible_magnitude_limit"]
            above_horizon = star_alt >= session.limits["minimum_altitude_deg"]
            visible = magnitude_visible and above_horizon
            if visible:
                visible_star_ids.append(star["id"])
            star_checks.append(
                {
                    "star_id": star["id"],
                    "mag": star["mag"],
                    "altitude_deg": round_number(star_alt),
                    "magnitude_visible": magnitude_visible,
                    "above_horizon": above_horizon,
                    "visible": visible,
                }
            )

        visible_bodies = _visible_bodies_for_constellation(
            constellation, bodies, session, wall_time
        )
        is_season_rep = constellation["season"] == session.session["season"]
        center_above = center_alt >= session.limits["minimum_altitude_deg"]
        if not is_season_rep:
            reason = "not_seasonal_representative"
        elif not center_above:
            reason = "constellation_center_below_horizon"
        elif not visible_star_ids:
            reason = "no_visible_star"
        elif len(visible_star_ids) < 2:
            reason = "insufficient_visible_stars"
        else:
            reason = "observable"

        is_candidate = reason == "observable"
        if is_candidate:
            candidate_ids.append(constellation_id)
        audit.append(
            {
                "constellation": constellation_id,
                "name_zh": constellation["name_zh"],
                "season": constellation["season"],
                "is_season_representative": is_season_rep,
                "representative_strength": constellation["representative_strength"],
                "center_altitude_deg": round_number(center_alt),
                "center_above_horizon": center_above,
                "visible_star_ids": visible_star_ids,
                "visible_star_count": len(visible_star_ids),
                "stars": star_checks,
                "visible_bodies": visible_bodies,
                "candidate": is_candidate,
                "reason": reason,
                "criteria": {
                    "season_match": is_season_rep,
                    "minimum_center_altitude_deg": session.limits["minimum_altitude_deg"],
                    "visible_magnitude_limit": session.limits["visible_magnitude_limit"],
                    "minimum_visible_stars": 2,
                },
            }
        )
    return audit, candidate_ids


def _interest_score(credit: float, switch_pressure: float) -> float:
    adjusted = max(0.0, credit) / (1.0 + max(0.0, switch_pressure))
    return 100.0 * (1.0 - math.exp(-adjusted / INTEREST_SCALE))


def _prompt_level(ordinal: int, budget: int) -> str:
    remaining = budget - ordinal
    if remaining <= 0:
        return "closing"
    if remaining <= max(1, budget // 3):
        return "emphasis"
    return "light"


def _parse_interaction(interaction: Any, step: int) -> dict[str, Any]:
    item = _require_mapping(interaction, f"interactions[{step}]")
    logical_t = _number(item.get("logical_t_s"), f"interactions[{step}].logical_t_s")
    if logical_t < 0.0:
        raise input_error("logical_t_s must be non-negative", step=step)
    action = item.get("action")
    if action not in ACTION_WEIGHTS:
        raise input_error(
            f"interactions[{step}].action must be one of {sorted(ACTION_WEIGHTS)}",
            step=step,
            details={"action": action},
        )
    duration = _number(item.get("duration_s"), f"interactions[{step}].duration_s")
    if duration < 0.0:
        raise input_error("duration_s must be non-negative", step=step)
    return {
        "logical_t_s": logical_t,
        "action": action,
        "duration_s": duration,
        "view": item.get("view"),
        "select_constellation": item.get("select_constellation"),
    }


class GuideEngine:
    def __init__(self, session: SessionData, *, initial_state: dict[str, Any] | None = None) -> None:
        self.session = session
        self.attention_credit = {key: 0.0 for key in session.constellation_map}
        self.switch_pressure = {key: 0.0 for key in session.constellation_map}
        self.alert = {key: 0.0 for key in session.constellation_map}
        self.states = {key: STATE_UNALERTED for key in session.constellation_map}
        self.memory: dict[str, dict[str, Any]] = {}
        self.observed: set[str] = set()
        self.delivered_prompts: set[str] = set()
        self.prompts: list[dict[str, Any]] = []
        self.deferred_prompts: list[dict[str, Any]] = []
        self.transitions: list[dict[str, Any]] = []
        self.candidates_seen: set[str] = set()
        self.visibility_history: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []
        self.state_snapshots: list[dict[str, Any]] = []
        self.previous_time: float | None = None
        self.last_focus: str | None = None
        self.last_prompt_t: float | None = None
        self.prompt_count = 0
        self.switch_events = 0
        self.revisit_events = 0
        self.total_focus_duration_s = 0.0
        if initial_state is not None:
            self._restore(initial_state)

    def _restore(self, state: dict[str, Any]) -> None:
        self.attention_credit = {
            key: float(value) for key, value in state["attention_credit"].items()
        }
        self.switch_pressure = {
            key: float(value) for key, value in state["switch_pressure"].items()
        }
        self.alert = {key: float(value) for key, value in state["alert"].items()}
        self.states = {key: str(value) for key, value in state["states"].items()}
        self.memory = copy.deepcopy(state["memory"])
        self.observed = set(state["observed"])
        self.delivered_prompts = set(state["delivered_prompts"])
        self.prompts = copy.deepcopy(state.get("prompts", []))
        self.deferred_prompts = copy.deepcopy(state.get("deferred_prompts", []))
        self.transitions = copy.deepcopy(state.get("transitions", []))
        self.candidates_seen = set(state.get("candidates_seen", []))
        self.visibility_history = []
        self.steps = []
        self.state_snapshots = []
        self.previous_time = (
            None if state.get("previous_time_s") is None else float(state["previous_time_s"])
        )
        self.last_focus = state.get("last_focus")
        self.last_prompt_t = (
            None if state.get("last_prompt_t_s") is None else float(state["last_prompt_t_s"])
        )
        self.prompt_count = int(state.get("prompt_count", 0))
        self.switch_events = int(state.get("switch_events", 0))
        self.revisit_events = int(state.get("revisit_events", 0))
        self.total_focus_duration_s = float(state.get("total_focus_duration_s", 0.0))

    def snapshot(self) -> dict[str, Any]:
        return {
            "previous_time_s": self.previous_time,
            "last_focus": self.last_focus,
            "last_prompt_t_s": self.last_prompt_t,
            "prompt_count": self.prompt_count,
            "switch_events": self.switch_events,
            "revisit_events": self.revisit_events,
            "total_focus_duration_s": self.total_focus_duration_s,
            "attention_credit": dict(self.attention_credit),
            "switch_pressure": dict(self.switch_pressure),
            "alert": dict(self.alert),
            "states": dict(self.states),
            "memory": copy.deepcopy(self.memory),
            "observed": sorted(self.observed),
            "delivered_prompts": sorted(self.delivered_prompts),
            "prompts": copy.deepcopy(self.prompts),
            "deferred_prompts": copy.deepcopy(self.deferred_prompts),
            "transitions": copy.deepcopy(self.transitions),
            "candidates_seen": sorted(self.candidates_seen),
        }

    def _state_after(self) -> dict[str, Any]:
        return {
            "previous_time_s": round_number(self.previous_time or 0.0),
            "last_focus": self.last_focus,
            "last_prompt_t_s": (
                None if self.last_prompt_t is None else round_number(self.last_prompt_t)
            ),
            "prompt_count": self.prompt_count,
            "switch_events": self.switch_events,
            "revisit_events": self.revisit_events,
            "total_focus_duration_s": round_number(self.total_focus_duration_s),
            "attention_credit": rounded_mapping(self.attention_credit, 12),
            "switch_pressure": rounded_mapping(self.switch_pressure, 12),
            "alert": rounded_mapping(self.alert, 12),
            "states": {key: self.states[key] for key in sorted(self.states)},
            "observed": sorted(self.observed),
            "memory_ids": sorted(self.memory),
            "delivered_prompts": sorted(self.delivered_prompts),
        }

    def _add_memory(self, constellation_id: str, source: str, step: int) -> dict[str, Any]:
        record = self.memory.get(constellation_id)
        added = record is None
        if record is None:
            record = {
                "constellation": constellation_id,
                "first_step": step,
                "first_source": source,
                "sources": [source],
                "last_seen_step": step,
                "revisit_count": 0,
            }
            self.memory[constellation_id] = record
        elif source not in record["sources"]:
            record["sources"].append(source)
            record["last_seen_step"] = step
        return {
            "constellation": constellation_id,
            "source": source,
            "step": step,
            "first_memory": added,
        }

    def _run(self, interactions: list[Any], start_index: int) -> EngineResult:
        for step in range(start_index, len(interactions)):
            self._process_step(interactions[step], step)
        return self.result()

    def run(self, interactions: list[Any], *, start_index: int = 0) -> EngineResult:
        try:
            return self._run(interactions, start_index)
        except GuideError as exc:
            exc.partial = {
                "steps": copy.deepcopy(self.steps),
                "state_snapshots": copy.deepcopy(self.state_snapshots),
                "final_state": self.snapshot(),
                "processed_steps": len(self.steps),
            }
            raise

    def _process_step(self, raw_interaction: Any, step: int) -> None:
        interaction = _parse_interaction(raw_interaction, step)
        logical_t = interaction["logical_t_s"]
        if self.previous_time is not None and logical_t < self.previous_time:
            raise GuideError(
                "E_TIME_REVERSED",
                f"step {step} logical time {logical_t} is earlier than {self.previous_time}",
                exit_code=EXIT_TIME_REVERSED,
                step=step,
                details={"previous_t_s": self.previous_time, "current_t_s": logical_t},
            )
        delta_t = 0.0 if self.previous_time is None else logical_t - self.previous_time
        wall_time = self.session.wall_time(logical_t)
        visibility_audit, candidate_ids = evaluate_visibility(self.session, wall_time, step)
        candidate_set = set(candidate_ids)
        self.candidates_seen.update(candidate_set)
        visible_by_id = {item["constellation"]: item for item in visibility_audit}

        attention_factor = 0.5 ** (delta_t / ATTENTION_HALF_LIFE_S)
        switch_factor = 0.5 ** (delta_t / SWITCH_HALF_LIFE_S)
        credit_before_total = sum(self.attention_credit.values())
        credit_before = dict(self.attention_credit)
        for constellation_id in self.attention_credit:
            self.attention_credit[constellation_id] *= attention_factor
            self.switch_pressure[constellation_id] *= switch_factor
        credit_after_total = sum(self.attention_credit.values())

        focus = _choose_focus(interaction, self.session, self.session.constellation_map, step)
        focus_id = focus["constellation"]
        switch_event = False
        dwell_gain = 0.0
        if focus_id is not None:
            if self.last_focus is not None and self.last_focus != focus_id:
                self.switch_pressure[focus_id] += 1.0
                self.switch_events += 1
                switch_event = True
            dwell_gain = interaction["duration_s"] * ACTION_WEIGHTS[interaction["action"]]
            self.attention_credit[focus_id] += dwell_gain
            self.total_focus_duration_s += interaction["duration_s"]

        interests: dict[str, dict[str, float]] = {}
        for constellation_id in sorted(self.session.constellation_map):
            credit = self.attention_credit[constellation_id]
            pressure = self.switch_pressure[constellation_id]
            interests[constellation_id] = {
                "credit": credit,
                "switch_pressure": pressure,
                "interest_score": _interest_score(credit, pressure),
            }

        actual_attention = bool(
            focus_id
            and (
                interaction["action"] == "select"
                or interaction["duration_s"] >= MIN_DWELL_FOR_MEMORY_S
            )
        )
        memory_additions: list[dict[str, Any]] = []
        if actual_attention and focus_id is not None:
            if focus_id in self.observed:
                memory_record = self.memory.get(focus_id)
                if memory_record is not None:
                    memory_record["revisit_count"] += 1
                    memory_record["last_seen_step"] = step
                    self.revisit_events += 1
            else:
                self.observed.add(focus_id)
            memory_additions.append(self._add_memory(focus_id, "observed", step))

        memory_hits: list[dict[str, Any]] = []
        for constellation_id in candidate_ids:
            if constellation_id in self.memory:
                record = self.memory[constellation_id]
                memory_hits.append(
                    {
                        "constellation": constellation_id,
                        "memory_sources": list(record["sources"]),
                        "first_step": record["first_step"],
                        "gain_multiplier": MEMORY_GAIN_MULTIPLIER,
                        "reason": "already_introduced",
                        "still_in_candidate_set": True,
                    }
                )

        alert_events: list[dict[str, Any]] = []
        step_transitions: list[dict[str, Any]] = []
        for constellation_id in candidate_ids:
            candidate = self.session.constellation_map[constellation_id]
            actual_focus = actual_attention and focus_id == constellation_id
            skip_gain = constellation_id in self.observed or actual_focus
            gap = max(
                0.0,
                candidate["representative_strength"]
                - interests[constellation_id]["interest_score"] / 100.0,
            )
            memory_hit = constellation_id in self.memory
            multiplier = MEMORY_GAIN_MULTIPLIER if memory_hit else 1.0
            gain = 0.0
            previous_alert = self.alert[constellation_id]
            if not skip_gain:
                gain = gap * delta_t * ALERT_GAIN_PER_SECOND * multiplier
                self.alert[constellation_id] += gain
            new_alert = self.alert[constellation_id]

            crossings: list[str] = []
            state_before = self.states[constellation_id]
            if (
                state_before == STATE_UNALERTED
                and previous_alert < WATCH_THRESHOLD <= new_alert
            ):
                self.states[constellation_id] = STATE_WATCHING
                crossings.append(STATE_WATCHING)
            if (
                self.states[constellation_id] == STATE_WATCHING
                and previous_alert < PROMPT_THRESHOLD <= new_alert
            ):
                self.states[constellation_id] = STATE_PROMPTED
                crossings.append(STATE_PROMPTED)

            previous_state = state_before
            for target_state in crossings:
                threshold = (
                    WATCH_THRESHOLD if target_state == STATE_WATCHING else PROMPT_THRESHOLD
                )
                transition = {
                    "step": step,
                    "logical_t_s": logical_t,
                    "constellation": constellation_id,
                    "from_state": previous_state,
                    "to_state": target_state,
                    "from_state_zh": STATE_LABELS_ZH[previous_state],
                    "to_state_zh": STATE_LABELS_ZH[target_state],
                    "previous_alert": round_number(previous_alert),
                    "alert": round_number(new_alert),
                    "crossed_threshold": threshold,
                }
                self.transitions.append(transition)
                step_transitions.append(transition)
                previous_state = target_state

            alert_events.append(
                {
                    "constellation": constellation_id,
                    "representative_strength": candidate["representative_strength"],
                    "interest_score": round_number(interests[constellation_id]["interest_score"]),
                    "interest_gap": round_number(gap),
                    "delta_t_s": round_number(delta_t),
                    "memory_hit": memory_hit,
                    "gain_multiplier": multiplier,
                    "skip_gain": skip_gain,
                    "skip_reason": (
                        "observed"
                        if constellation_id in self.observed
                        else "actual_focus"
                        if actual_focus
                        else None
                    ),
                    "gain": round_number(gain),
                    "previous_alert": round_number(previous_alert),
                    "alert": round_number(new_alert),
                    "state": self.states[constellation_id],
                    "crossings": crossings,
                }
            )

        ready = [
            constellation_id
            for constellation_id in candidate_ids
            if self.states[constellation_id] == STATE_PROMPTED
            and constellation_id not in self.delivered_prompts
            and constellation_id not in self.observed
            and not (actual_attention and focus_id == constellation_id)
        ]
        ready.sort(
            key=lambda constellation_id: (
                -self.session.constellation_map[constellation_id]["representative_strength"],
                -self.alert[constellation_id],
                constellation_id,
            )
        )
        prompt: dict[str, Any] | None = None
        deferred: list[dict[str, Any]] = []
        if ready:
            if self.prompt_count >= PROMPT_BUDGET:
                for constellation_id in ready:
                    deferred.append(
                        self._deferred_record(
                            step,
                            logical_t,
                            constellation_id,
                            "budget_exhausted",
                            None,
                        )
                    )
            elif (
                self.last_prompt_t is not None
                and logical_t - self.last_prompt_t < PROMPT_COOLDOWN_S
            ):
                for constellation_id in ready:
                    deferred.append(
                        self._deferred_record(
                            step,
                            logical_t,
                            constellation_id,
                            "cooldown",
                            None,
                        )
                    )
            else:
                selected = ready[0]
                for constellation_id in ready[1:]:
                    deferred.append(
                        self._deferred_record(
                            step,
                            logical_t,
                            constellation_id,
                            "same_step_priority",
                            selected,
                        )
                    )
                prompt = self._deliver_prompt(selected, step, logical_t)

        memory_additions_after_prompt: list[dict[str, Any]] = []
        if prompt is not None:
            memory_additions_after_prompt.append(
                self._add_memory(prompt["constellation"], "prompt", step)
            )
            self.delivered_prompts.add(prompt["constellation"])
            self.prompts.append(prompt)
            self.prompt_count += 1
            self.last_prompt_t = logical_t
        for record in memory_additions_after_prompt:
            memory_additions.append(record)
        for record in deferred:
            record["state"] = self.states[record["constellation"]]
            record["alert"] = round_number(self.alert[record["constellation"]])
            self.deferred_prompts.append(record)

        visible_candidates = [
            {
                key: visible_by_id[constellation_id][key]
                for key in (
                    "constellation",
                    "name_zh",
                    "representative_strength",
                    "center_altitude_deg",
                    "visible_star_ids",
                    "visible_star_count",
                    "visible_bodies",
                    "reason",
                )
            }
            for constellation_id in candidate_ids
        ]
        seasonal_exclusions = [
            {
                "constellation": item["constellation"],
                "name_zh": item["name_zh"],
                "reason": item["reason"],
                "center_altitude_deg": item["center_altitude_deg"],
                "visible_star_ids": item["visible_star_ids"],
                "visible_bodies": item["visible_bodies"],
            }
            for item in visibility_audit
            if item["is_season_representative"] and not item["candidate"]
        ]
        self.previous_time = logical_t
        if focus_id is not None:
            self.last_focus = focus_id
        step_record = {
            "step": step,
            "logical_t_s": round_number(logical_t),
            "wall_time_utc": wall_time.isoformat(),
            "delta_t_s": round_number(delta_t),
            "action": interaction["action"],
            "duration_s": interaction["duration_s"],
            "focus": focus,
            "attention_decay": {
                "delta_t_s": round_number(delta_t),
                "attention_factor": round_number(attention_factor, 12),
                "switch_factor": round_number(switch_factor, 12),
                "credit_before_total": round_number(credit_before_total),
                "credit_after_decay_total": round_number(credit_after_total),
                "focus_credit_before": (
                    None
                    if focus_id is None
                    else round_number(credit_before.get(focus_id, 0.0))
                ),
                "dwell_gain": round_number(dwell_gain),
                "switch_event": switch_event,
                "switch_pressure_after": (
                    None if focus_id is None else round_number(self.switch_pressure[focus_id])
                ),
            },
            "interests": {
                constellation_id: {
                    "credit": round_number(values["credit"]),
                    "switch_pressure": round_number(values["switch_pressure"]),
                    "interest_score": round_number(values["interest_score"]),
                }
                for constellation_id, values in interests.items()
            },
            "candidate_ids": candidate_ids,
            "candidates": visible_candidates,
            "seasonal_exclusions": seasonal_exclusions,
            "visibility_audit": visibility_audit,
            "candidate_alerts": alert_events,
            "alert_transitions": step_transitions,
            "memory_hits": memory_hits,
            "memory_additions": memory_additions,
            "prompt": prompt,
            "deferred_prompts": deferred,
            "observed_ids": sorted(self.observed),
            "state_after": self._state_after(),
        }
        self.steps.append(step_record)
        self.state_snapshots.append(self.snapshot())
        self.visibility_history.append(
            {
                "step": step,
                "wall_time_utc": wall_time.isoformat(),
                "candidate_ids": candidate_ids,
                "seasonal_exclusions": seasonal_exclusions,
            }
        )

    def _deferred_record(
        self,
        step: int,
        logical_t: float,
        constellation_id: str,
        reason: str,
        winner: str | None,
    ) -> dict[str, Any]:
        candidate = self.session.constellation_map[constellation_id]
        return {
            "step": step,
            "logical_t_s": round_number(logical_t),
            "constellation": constellation_id,
            "name_zh": candidate["name_zh"],
            "representative_strength": candidate["representative_strength"],
            "reason": reason,
            "reason_zh": {
                "budget_exhausted": "提示预算不足",
                "cooldown": "提示冷却中",
                "same_step_priority": "同一时刻选择了更高优先级候选",
            }[reason],
            "winner": winner,
        }

    def _deliver_prompt(self, constellation_id: str, step: int, logical_t: float) -> dict[str, Any]:
        candidate = self.session.constellation_map[constellation_id]
        ordinal = self.prompt_count + 1
        level = _prompt_level(ordinal, PROMPT_BUDGET)
        prompt = {
            "prompt_id": f"P{ordinal:03d}",
            "step": step,
            "logical_t_s": round_number(logical_t),
            "constellation": constellation_id,
            "name_zh": candidate["name_zh"],
            "level": level,
            "level_zh": PROMPT_LEVEL_LABELS_ZH[level],
            "ordinal": ordinal,
            "budget": PROMPT_BUDGET,
            "alert": round_number(self.alert[constellation_id]),
            "representative_strength": candidate["representative_strength"],
            "priority": {
                "representative_strength": candidate["representative_strength"],
                "alert": round_number(self.alert[constellation_id]),
            },
            "text": PROMPT_LEVEL_TEXTS[level].format(
                name=candidate["name_zh"],
                season=SEASON_LABELS_ZH[self.session.session["season"]],
            ),
        }
        return prompt

    def result(self) -> EngineResult:
        return EngineResult(
            steps=self.steps,
            state_snapshots=self.state_snapshots,
            final_state=self.snapshot(),
            session=self.session.public_session,
            constellation_map=self.session.constellation_map,
            observed=set(self.observed),
            memory=copy.deepcopy(self.memory),
            prompts=copy.deepcopy(self.prompts),
            deferred_prompts=copy.deepcopy(self.deferred_prompts),
            transitions=copy.deepcopy(self.transitions),
            candidates_seen=set(self.candidates_seen),
            visibility_history=copy.deepcopy(self.visibility_history),
            stats={
                "switch_events": self.switch_events,
                "revisit_events": self.revisit_events,
                "total_focus_duration_s": round_number(self.total_focus_duration_s),
                "prompt_count": self.prompt_count,
                "deferred_prompt_records": len(self.deferred_prompts),
            },
        )


def run_engine(
    session: SessionData,
    interactions: list[Any] | None = None,
    *,
    start_index: int = 0,
    initial_state: dict[str, Any] | None = None,
) -> EngineResult:
    source = session.interactions if interactions is None else interactions
    engine = GuideEngine(session, initial_state=initial_state)
    return engine.run(source, start_index=start_index)
