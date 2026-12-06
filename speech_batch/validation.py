"""Per-event validation that keeps processing all other logical windows."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable, Mapping

from .config import SchedulerConfig
from .models import Job, ValidationIssue
from .util import NumberParseError, as_decimal, json_number, safe_json_value


REQUIRED_FIELDS = ("job_id", "arrival_time", "audio_duration", "target_text_length", "priority")


def _issue(
    code: str,
    job_id: str,
    event_seq: int,
    field: str | None,
    value: Any,
    message: str,
) -> ValidationIssue:
    return ValidationIssue(
        error_code=code,
        job_id=job_id,
        event_seq=event_seq,
        field=field,
        value=safe_json_value(value),
        message=message,
        stage="event",
    )


def validate_events(
    raw_events: Iterable[Any],
    config: SchedulerConfig,
    window_length: Decimal | None = None,
) -> tuple[list[Job], list[ValidationIssue]]:
    """Validate each event independently; invalid records never stop other windows."""
    jobs: list[Job] = []
    issues: list[ValidationIssue] = []
    seen_job_ids: set[str] = set()
    width = window_length or config.window_length

    for event_seq, raw in enumerate(raw_events):
        if not isinstance(raw, Mapping):
            issues.append(
                _issue(
                    "E_EVENT_NOT_OBJECT",
                    f"<event-{event_seq}>",
                    event_seq,
                    None,
                    raw,
                    "事件必须是包含作业字段的对象",
                )
            )
            continue

        raw_job_id = raw.get("job_id")
        if raw_job_id is None or str(raw_job_id).strip() == "":
            job_id = f"<missing-job-id-{event_seq}>"
            issues.append(
                _issue("E_MISSING_JOB_ID", job_id, event_seq, "job_id", raw_job_id, "缺少提交标识")
            )
            continue
        job_id = str(raw_job_id)

        missing = [field for field in REQUIRED_FIELDS if field not in raw or raw.get(field) is None]
        if missing:
            for field in missing:
                issues.append(
                    _issue("E_MISSING_FIELD", job_id, event_seq, field, None, f"缺少字段 {field}")
                )
            continue

        if job_id in seen_job_ids:
            issues.append(
                _issue(
                    "E_DUPLICATE_JOB_ID",
                    job_id,
                    event_seq,
                    "job_id",
                    job_id,
                    "提交标识重复，后续重复记录被拒收",
                )
            )
            continue

        parsed: dict[str, Decimal] = {}
        has_error = False
        for field in ("arrival_time", "audio_duration", "target_text_length", "priority"):
            try:
                parsed[field] = as_decimal(raw[field], field)
            except NumberParseError as exc:
                issues.append(_issue("E_INVALID_NUMBER", job_id, event_seq, field, raw[field], str(exc)))
                has_error = True

        if "arrival_time" in parsed and parsed["arrival_time"] < 0:
            issues.append(
                _issue(
                    "E_NEGATIVE_ARRIVAL_TIME",
                    job_id,
                    event_seq,
                    "arrival_time",
                    json_number(parsed["arrival_time"]),
                    "到达逻辑时刻不能为负值",
                )
            )
            has_error = True
        if "audio_duration" in parsed and parsed["audio_duration"] < 0:
            issues.append(
                _issue(
                    "E_NEGATIVE_DURATION",
                    job_id,
                    event_seq,
                    "audio_duration",
                    json_number(parsed["audio_duration"]),
                    "音频时长不能为负值",
                )
            )
            has_error = True
        if "target_text_length" in parsed and parsed["target_text_length"] < 0:
            issues.append(
                _issue(
                    "E_NEGATIVE_TEXT_LENGTH",
                    job_id,
                    event_seq,
                    "target_text_length",
                    json_number(parsed["target_text_length"]),
                    "目标文本长度不能为负值",
                )
            )
            has_error = True
        if "priority" in parsed and parsed["priority"] < 0:
            issues.append(
                _issue(
                    "E_NEGATIVE_PRIORITY",
                    job_id,
                    event_seq,
                    "priority",
                    json_number(parsed["priority"]),
                    "优先级不能为负值；数值越大优先级越高",
                )
            )
            has_error = True

        if has_error:
            continue

        theoretical_cost = parsed["audio_duration"] * config.cost_unit_price
        if theoretical_cost > config.cost_limit:
            issues.append(
                _issue(
                    "E_COST_LIMIT_BELOW_THEORETICAL_COST",
                    job_id,
                    event_seq,
                    "cost_limit",
                    json_number(config.cost_limit),
                    (
                        "成本上限低于该单条最长音频的理论最低成本："
                        f"{json_number(theoretical_cost)} > {json_number(config.cost_limit)}"
                    ),
                )
            )
            continue

        origin_window_no = int(parsed["arrival_time"] / width) + 1
        jobs.append(
            Job(
                event_seq=event_seq,
                job_id=job_id,
                arrival_time=parsed["arrival_time"],
                audio_duration=parsed["audio_duration"],
                target_text_length=parsed["target_text_length"],
                priority=parsed["priority"],
                origin_window_no=origin_window_no,
            )
        )
        seen_job_ids.add(job_id)

    jobs.sort(key=lambda job: job.order_key())
    issues.sort(key=lambda issue: (issue.event_seq, issue.error_code, issue.field or ""))
    return jobs, issues

