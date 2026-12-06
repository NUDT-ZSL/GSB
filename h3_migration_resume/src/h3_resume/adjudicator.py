from __future__ import annotations

from typing import Any

from .domain import FAILED, PASSED, TIMEOUT, VALIDATING


def _address_matches(actual: Any, expected: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    if not isinstance(actual, dict):
        return True, {"response_path_present": False}
    checks: dict[str, Any] = {"response_path_present": True}
    matched = True
    for field_name in ("local_address", "remote_address"):
        actual_value = actual.get(field_name)
        expected_value = expected.get(field_name)
        field_ok = actual_value is None or actual_value == expected_value
        checks[field_name] = {"actual": actual_value, "expected": expected_value, "ok": field_ok}
        matched = matched and field_ok
    return matched, checks


def adjudicate_validation(sample: dict[str, Any], migration: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    timeout_ms = int(sample.get("timeout_ms") or config["validation_timeout_ms"])
    challenge_time = int(sample["challenge_time"])
    deadline_time = challenge_time + timeout_ms
    response_time = sample.get("response_time")
    reported = str(sample.get("reported_verdict", "pending")).strip().lower()

    result: dict[str, Any] = {
        "validation_id": sample.get("validation_id"),
        "challenge_id": sample.get("challenge_id"),
        "challenge_time": challenge_time,
        "deadline_time": deadline_time,
        "timeout_ms": timeout_ms,
        "response_time": response_time,
        "reported_verdict": reported,
        "status": VALIDATING,
        "reason_code": "awaiting_response",
        "reason_message": "已发出路径验证挑战，尚未收到可裁决响应",
        "timed_out": False,
        "terminal_time": None,
        "checks": {},
    }

    if reported == TIMEOUT or reported in {"no_response", "response_timeout"}:
        result.update(
            status=TIMEOUT,
            reason_code="reported_timeout_sample",
            reason_message="路径验证样本明确标记为超时",
            timed_out=True,
            terminal_time=sample.get("observed_at_ms") or deadline_time,
        )
        return result

    if response_time is None:
        return result

    response_time_int = int(response_time)
    elapsed = response_time_int - challenge_time
    result["elapsed_ms"] = elapsed
    timing_ok = 0 <= elapsed <= timeout_ms
    result["checks"]["timing"] = {
        "elapsed_ms": elapsed,
        "timeout_ms": timeout_ms,
        "ok": timing_ok,
    }
    if not timing_ok:
        result.update(
            status=TIMEOUT,
            reason_code="response_after_timeout",
            reason_message=f"验证响应耗时 {elapsed}ms，超过配置超时 {timeout_ms}ms",
            timed_out=True,
            terminal_time=deadline_time,
        )
        return result

    expected_token = sample.get("challenge_token") or sample.get("token")
    echo_token = sample.get("challenge_echo") or sample.get("echo_token") or sample.get("response_token")
    token_ok = expected_token is None or echo_token == expected_token
    result["checks"]["challenge_echo"] = {
        "expected_present": expected_token is not None,
        "ok": token_ok,
    }

    path_ok, path_checks = _address_matches(sample.get("response_path"), migration.get("new_path", {}))
    result["checks"]["response_path"] = path_checks

    if not token_ok:
        result.update(
            status=FAILED,
            reason_code="challenge_echo_mismatch",
            reason_message="验证响应回显的 challenge token 与挑战不一致",
            terminal_time=response_time_int,
        )
        return result
    if not path_ok:
        result.update(
            status=FAILED,
            reason_code="response_path_mismatch",
            reason_message="验证响应来源路径与迁移后的新路径不一致",
            terminal_time=response_time_int,
        )
        return result
    if reported in {"invalid", "failed", "rejected", "reject", "failure"}:
        result.update(
            status=FAILED,
            reason_code="sample_reported_invalid",
            reason_message="路径验证响应被样本标记为无效",
            terminal_time=response_time_int,
        )
        return result
    if reported in {"valid", "accepted", "pass", "passed", "success", "ok"} or reported == "pending":
        result.update(
            status=PASSED,
            reason_code="challenge_response_accepted",
            reason_message="挑战回显、响应时限和新路径均校验通过",
            terminal_time=response_time_int,
        )
        return result

    result.update(
        status=FAILED,
        reason_code="unrecognized_validation_verdict",
        reason_message=f"无法识别的验证裁决: {reported}",
        terminal_time=response_time_int,
    )
    return result


def timeout_validation(migration: dict[str, Any], deadline_time: int, timeout_ms: int) -> dict[str, Any]:
    validation = migration.get("validation")
    if validation is None:
        validation = {
            "validation_id": None,
            "challenge_id": None,
            "challenge_time": migration["logical_time"],
            "deadline_time": deadline_time,
            "timeout_ms": timeout_ms,
            "response_time": None,
            "reported_verdict": "timeout",
            "checks": {},
        }
        migration["validation"] = validation
    if validation.get("status") == VALIDATING:
        validation.update(
            status=TIMEOUT,
            reason_code="validation_response_timeout",
            reason_message=f"截至逻辑时刻 {deadline_time} 仍未收到有效路径验证响应",
            timed_out=True,
            terminal_time=deadline_time,
        )
    migration["status"] = validation["status"]
    return validation
