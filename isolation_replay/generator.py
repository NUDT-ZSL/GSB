"""Deterministic multi-team shadow-replay dataset generator."""

from __future__ import annotations

import csv
import io
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .config import ExperimentConfig


REQUEST_COLUMNS = (
    "request_id",
    "record_type",
    "source_team",
    "target_team",
    "equipment_id",
    "topic",
    "request_time",
    "operation",
    "scenario",
    "expected_result",
    "expected_admitted",
    "expected_violation_types",
    "expected_rule_refs",
    "expected_delivery",
    "expected_error_field",
    "expected_error_reason",
)

ACCOUNT_COLUMNS = ("team", "account_id", "equipment_id", "channel_name", "connected")
MATRIX_COLUMNS = ("rule_id", "team", "topic", "allowed")
WHITELIST_COLUMNS = ("rule_id", "source_team", "target_team", "topic", "allowed")
BASE_TIME = datetime(2026, 12, 8, 8, 0, 0, tzinfo=timezone(timedelta(hours=8)))


@dataclass(frozen=True)
class TeamSpec:
    team: str
    channel_name: str
    account_ids: tuple[str, ...]
    equipment_ids: tuple[str, ...]
    topics: tuple[str, ...]


def _canonical(value: Any) -> str:
    return str(value).strip().upper()


def _raw_teams(raw: Mapping[str, Any], team_count: int, team_size: int) -> tuple[TeamSpec, ...]:
    raw_items = list(raw.get("teams", ()))
    if not raw_items:
        raw_items = [
            {
                "team": f"TEAM_{index + 1:02d}",
                "channel_name": f"shadow:TEAM_{index + 1:02d}",
                "topics": [f"stand:T{index + 1:02d}"],
            }
            for index in range(team_count)
        ]
    result: list[TeamSpec] = []
    for index, item in enumerate(raw_items[:team_count]):
        if not isinstance(item, Mapping):
            continue
        team = _canonical(item.get("team", f"TEAM_{index + 1:02d}"))
        channel_name = str(
            item.get("channel_name") or item.get("shadow_channel") or f"shadow:{team}"
        ).strip()
        equipment_values = item.get("equipment_ids")
        if equipment_values:
            equipment_ids = tuple(_canonical(value) for value in equipment_values)
        else:
            equipment_ids = tuple(
                f"EQ-{team}-{equipment_index + 1:02d}"
                for equipment_index in range(team_size)
            )
        account_values = item.get("account_ids")
        if account_values:
            account_ids = tuple(str(value).strip() for value in account_values)
        else:
            account_ids = tuple(
                f"ACCT-{team}-{equipment_index + 1:02d}"
                for equipment_index in range(len(equipment_ids))
            )
        topic_values = item.get("topics")
        if topic_values:
            topics = tuple(str(value).strip() for value in topic_values)
        else:
            topics = tuple(f"topic:{team}:{index + 1:02d}" for index in range(team_size))
        if not equipment_ids or not topics:
            raise ValueError(f"班组 {team} 必须配置设备和话题")
        if len(account_ids) < len(equipment_ids):
            raise ValueError(f"班组 {team} 账号数量少于设备数量")
        result.append(
            TeamSpec(
                team=team,
                channel_name=channel_name,
                account_ids=account_ids,
                equipment_ids=equipment_ids,
                topics=topics,
            )
        )
    if len(result) < 2:
        raise ValueError("确定性生成器至少需要两个班组")
    return tuple(result)


def _write_csv(columns: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(columns), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _allocate_counts(
    ratios: Mapping[str, float], request_count: int
) -> dict[str, int]:
    keys = list(ratios)
    required = {
        "legal_subscription",
        "cross_team_subscription",
        "unauthorized_write",
        "unknown_team",
        "whitelisted_write",
        "both_violation",
    }
    counts: dict[str, int] = {}
    for key in keys:
        ratio = max(0.0, float(ratios[key]))
        count = int(math.floor(ratio * request_count + 1e-9))
        if ratio > 0:
            count = max(1, count)
        counts[key] = count

    for key in required:
        if key in ratios and counts.get(key, 0) == 0:
            counts[key] = 1

    total = sum(counts.values())
    if total > request_count:
        reducible = [
            key
            for key in keys
            if key not in required and counts[key] > 1
        ]
        while total > request_count and reducible:
            key = reducible[0]
            counts[key] -= 1
            total -= 1
            if counts[key] <= 1:
                reducible.pop(0)
        if total > request_count:
            raise ValueError("违规比例配置无法容纳所有必需场景，请增加 request_count")

    fill_key = "legal_subscription" if "legal_subscription" in counts else keys[0]
    counts[fill_key] += request_count - total
    return counts


def _team_topic_map(teams: Sequence[TeamSpec]) -> dict[str, tuple[str, ...]]:
    return {team.team: team.topics for team in teams}


def _whitelist_rows(
    raw: Mapping[str, Any], teams: Sequence[TeamSpec]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    configured = raw.get("write_whitelist")
    rows: list[dict[str, Any]] = []
    if configured:
        for index, item in enumerate(configured):
            if not isinstance(item, Mapping):
                continue
            rows.append(
                {
                    "rule_id": str(item.get("rule_id") or f"WL-{index + 1:03d}"),
                    "source_team": _canonical(item.get("source_team", teams[0].team)),
                    "target_team": _canonical(item.get("target_team", teams[1].team)),
                    "topic": str(item.get("topic", teams[1].topics[0])).strip(),
                    "allowed": "true" if bool(item.get("allowed", True)) else "false",
                }
            )
    if not rows:
        rows.append(
            {
                "rule_id": "WL-001",
                "source_team": teams[0].team,
                "target_team": teams[1].team,
                "topic": teams[1].topics[0],
                "allowed": "true",
            }
        )
    metadata = [
        {
            "rule_id": row["rule_id"],
            "source_team": row["source_team"],
            "target_team": row["target_team"],
            "topic": row["topic"],
            "allowed": row["allowed"] == "true",
        }
        for row in rows
    ]
    return rows, metadata


def _whitelist_covers(
    source_team: str,
    target_team: str,
    topic: str,
    whitelist_metadata: Sequence[Mapping[str, Any]],
) -> bool:
    return any(
        rule["source_team"] == source_team
        and rule["target_team"] == target_team
        and rule["topic"] == topic
        and rule["allowed"]
        for rule in whitelist_metadata
    )


def _choose_cross_topic(
    rng: random.Random,
    source: TeamSpec,
    target: TeamSpec,
    whitelist_metadata: Sequence[Mapping[str, Any]],
    *,
    must_be_whitelisted: bool,
) -> str:
    candidates = [
        topic
        for topic in target.topics
        if _whitelist_covers(source.team, target.team, topic, whitelist_metadata)
        == must_be_whitelisted
    ]
    if candidates:
        return rng.choice(candidates)
    if must_be_whitelisted:
        covered = [
            rule
            for rule in whitelist_metadata
            if rule["source_team"] == source.team
            and rule["target_team"] == target.team
            and rule["allowed"]
        ]
        if covered:
            return str(covered[0]["topic"])
    return rng.choice(target.topics)


def _row_time(index: int, *, non_monotonic: bool) -> str:
    offset = index * 2
    if non_monotonic:
        offset -= 6
    value = BASE_TIME + timedelta(minutes=offset)
    return value.isoformat(timespec="seconds")


def render_dataset(config: ExperimentConfig) -> dict[str, str]:
    """Render all sample inputs without touching the filesystem."""

    raw = config.raw
    teams = _raw_teams(raw, config.team_count, config.team_size)
    account_rows = []
    for team in teams:
        for equipment_index, equipment_id in enumerate(team.equipment_ids):
            account_rows.append(
                {
                    "team": team.team,
                    "account_id": team.account_ids[equipment_index],
                    "equipment_id": equipment_id,
                    "channel_name": team.channel_name,
                    "connected": "true",
                }
            )

    matrix_rows = []
    matrix_metadata: list[dict[str, Any]] = []
    for team in teams:
        for topic_index, topic in enumerate(team.topics):
            rule_id = f"VIS-{team.team}-{topic_index + 1:03d}"
            matrix_rows.append(
                {
                    "rule_id": rule_id,
                    "team": team.team,
                    "topic": topic,
                    "allowed": "true",
                }
            )
            matrix_metadata.append(
                {
                    "rule_id": rule_id,
                    "team": team.team,
                    "topic": topic,
                    "allowed": True,
                }
            )

    whitelist_rows, whitelist_metadata = _whitelist_rows(raw, teams)
    counts = _allocate_counts(config.violation_ratios, config.request_count)
    scenarios = [
        scenario
        for scenario, count in counts.items()
        for _ in range(max(0, count))
    ][: config.request_count]
    rng = random.Random(config.seed)
    rng.shuffle(scenarios)
    valid_scenarios = {
        "legal_subscription",
        "legal_write",
        "cross_team_subscription",
        "unauthorized_write",
        "whitelisted_write",
        "both_violation",
    }
    for index, scenario in enumerate(scenarios):
        if scenario != "non_monotonic":
            continue
        if index > 0 and scenarios[index - 1] in valid_scenarios:
            continue
        replacement = next(
            (
                candidate_index
                for candidate_index in range(index + 1, len(scenarios))
                if scenarios[candidate_index] in valid_scenarios
            ),
            None,
        )
        if replacement is None:
            raise ValueError("无法为请求时刻非单调场景安排有效前序请求")
        scenarios[index], scenarios[replacement] = (
            scenarios[replacement],
            scenarios[index],
        )
    team_topic_map = _team_topic_map(teams)

    request_rows: list[dict[str, Any]] = []
    for index, scenario in enumerate(scenarios):
        source = rng.choice(teams)
        other = rng.choice([team for team in teams if team.team != source.team])
        target = other
        topic = rng.choice(source.topics)
        operation = "subscribe"
        record_type = "subscription"
        expected_result = "delivered"
        expected_admitted = "true"
        expected_violation_types = ""
        expected_rule_refs = ""
        expected_delivery = "delivered"
        expected_error_field = ""
        expected_error_reason = ""
        target_team = source.team

        if scenario == "legal_subscription":
            operation = "subscribe"
            record_type = "subscription"
            topic = rng.choice(source.topics)
            target_team = source.team
            expected_rule_refs = next(
                rule["rule_id"]
                for rule in matrix_metadata
                if rule["team"] == source.team and rule["topic"] == topic
            )
        elif scenario == "legal_write":
            operation = "write"
            record_type = "event"
            topic = rng.choice(source.topics)
            target_team = source.team
            expected_rule_refs = f"SAME-TEAM-WRITE:{source.team}"
        elif scenario == "cross_team_subscription":
            operation = "subscribe"
            record_type = "subscription"
            topic = rng.choice(other.topics)
            target_team = other.team
            expected_result = "not_admitted"
            expected_admitted = "false"
            expected_violation_types = "subscription"
            expected_rule_refs = (
                f"MISSING:VISIBILITY:{source.team}:{topic}"
            )
            expected_delivery = "not_delivered"
        elif scenario == "unauthorized_write":
            operation = "write"
            record_type = "event"
            topic = _choose_cross_topic(
                rng,
                source,
                other,
                whitelist_metadata,
                must_be_whitelisted=False,
            )
            target_team = other.team
            expected_result = "not_admitted"
            expected_admitted = "false"
            expected_violation_types = "write"
            expected_rule_refs = (
                f"MISSING:WRITE-WHITELIST:{source.team}:{other.team}:{topic}"
            )
            expected_delivery = "not_delivered"
        elif scenario == "whitelisted_write":
            allowed_rules = [
                rule
                for rule in whitelist_metadata
                if rule["allowed"] and rule["source_team"] in team_topic_map
            ]
            rule = rng.choice(allowed_rules)
            source = next(team for team in teams if team.team == rule["source_team"])
            target = next(team for team in teams if team.team == rule["target_team"])
            operation = "write"
            record_type = "event"
            topic = str(rule["topic"])
            target_team = target.team
            expected_rule_refs = str(rule["rule_id"])
        elif scenario == "both_violation":
            operation = "both"
            record_type = "mixed"
            topic = _choose_cross_topic(
                rng,
                source,
                other,
                whitelist_metadata,
                must_be_whitelisted=False,
            )
            target_team = other.team
            expected_result = "not_admitted"
            expected_admitted = "false"
            expected_violation_types = "subscription|write"
            expected_rule_refs = (
                f"MISSING:VISIBILITY:{source.team}:{topic};"
                f"MISSING:WRITE-WHITELIST:{source.team}:{other.team}:{topic}"
            )
            expected_delivery = "not_delivered"
        elif scenario == "unknown_team":
            operation = "subscribe"
            record_type = "subscription"
            source = TeamSpec(
                team="UNKNOWN_TEAM",
                channel_name="shadow:UNKNOWN_TEAM",
                account_ids=("ACCT-UNKNOWN",),
                equipment_ids=("EQ-UNKNOWN",),
                topics=("topic:unknown",),
            )
            target_team = teams[0].team
            topic = teams[0].topics[0]
            expected_result = "load_error"
            expected_admitted = ""
            expected_delivery = ""
            expected_error_field = "source_team"
            expected_error_reason = "班组未知"
        elif scenario == "bad_equipment":
            operation = "subscribe"
            record_type = "subscription"
            topic = rng.choice(source.topics)
            target_team = source.team
            expected_result = "load_error"
            expected_admitted = ""
            expected_delivery = ""
            expected_error_field = "equipment_id"
            expected_error_reason = "设备编号不在账号清单内"
        elif scenario == "empty_topic":
            operation = "subscribe"
            record_type = "subscription"
            topic = ""
            target_team = source.team
            expected_result = "load_error"
            expected_admitted = ""
            expected_delivery = ""
            expected_error_field = "topic"
            expected_error_reason = "话题标识为空"
        elif scenario == "non_monotonic":
            operation = "subscribe"
            record_type = "subscription"
            topic = rng.choice(source.topics)
            target_team = source.team
            expected_result = "load_error"
            expected_admitted = ""
            expected_delivery = ""
            expected_error_field = "request_time"
            expected_error_reason = "请求时刻非单调"
        else:
            raise ValueError(f"未知生成场景: {scenario}")

        if scenario == "bad_equipment":
            equipment_id = "EQ-NOT-IN-INVENTORY"
        elif scenario == "unknown_team":
            equipment_id = "EQ-UNKNOWN"
        else:
            equipment_index = 0
            if source.team in {team.team for team in teams}:
                equipment_index = rng.randrange(len(source.equipment_ids))
            equipment_id = source.equipment_ids[equipment_index]

        request_rows.append(
            {
                "request_id": f"REQ-{index + 1:04d}",
                "record_type": record_type,
                "source_team": source.team,
                "target_team": target_team,
                "equipment_id": equipment_id,
                "topic": topic,
                "request_time": _row_time(
                    index, non_monotonic=scenario == "non_monotonic"
                ),
                "operation": operation,
                "scenario": scenario,
                "expected_result": expected_result,
                "expected_admitted": expected_admitted,
                "expected_violation_types": expected_violation_types,
                "expected_rule_refs": expected_rule_refs,
                "expected_delivery": expected_delivery,
                "expected_error_field": expected_error_field,
                "expected_error_reason": expected_error_reason,
            }
        )

    return {
        "accounts": _write_csv(ACCOUNT_COLUMNS, account_rows),
        "visibility_matrix": _write_csv(MATRIX_COLUMNS, matrix_rows),
        "write_whitelist": _write_csv(WHITELIST_COLUMNS, whitelist_rows),
        "requests": _write_csv(REQUEST_COLUMNS, request_rows),
    }


def generate_dataset(
    config: ExperimentConfig, destination_dir: str | Path | None = None
) -> dict[str, Path]:
    rendered = render_dataset(config)
    if destination_dir is None:
        targets = {
            "accounts": config.accounts_path,
            "visibility_matrix": config.visibility_matrix_path,
            "write_whitelist": config.write_whitelist_path,
            "requests": config.request_files[0],
        }
    else:
        output_dir = Path(destination_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        targets = {
            "accounts": output_dir / "shadow_accounts.csv",
            "visibility_matrix": output_dir / "visibility_matrix.csv",
            "write_whitelist": output_dir / "write_whitelist.csv",
            "requests": output_dir / "requests.csv",
        }
    for key, path in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(rendered[key])
    return targets
