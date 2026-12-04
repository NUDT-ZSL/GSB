"""回放客户端：把固定种子脚本按逻辑时刻顺序发到运行中的服务。

串行发送（上一个请求得到裁决后再发下一个）保证服务端处理顺序与脚本
逻辑顺序一致，因此同一 seed 的逐条裁决可复现。遇到脚本标记
``retryOnConflict`` 的步骤且收到 409 时，客户端执行真实重试协议：
先 ``GET`` 最新对象版本，再用该版本原样重提同一配置。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from . import (
    REPLAY_RESULT_FILENAME,
    SEQUENCE_FILENAME,
    DEFAULT_SEED,
)
from .paths import resolve_data_dir
from .seed import generate_sequence


class ReplayClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8765", timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()

    def health(self) -> dict[str, Any]:
        response = self.session.get(f"{self.base_url}/api/health", timeout=self.timeout)
        response.raise_for_status()
        return response.json()

    def wait_for_health(self, attempts: int = 60, interval: float = 0.25) -> dict[str, Any]:
        import time

        last_error: Exception | None = None
        for _ in range(attempts):
            try:
                return self.health()
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                time.sleep(interval)
        raise RuntimeError(f"服务在限定时间内未就绪: {last_error}")

    def import_document(self, document: Any) -> dict[str, Any]:
        response = self.session.post(
            f"{self.base_url}/api/import",
            json=document,
            timeout=self.timeout,
        )
        return {"statusCode": response.status_code, "body": _safe_json(response)}

    def get_object(self, object_id: str) -> dict[str, Any]:
        response = self.session.get(
            f"{self.base_url}/api/objects/{object_id}", timeout=self.timeout
        )
        response.raise_for_status()
        return response.json()

    def send_update(
        self,
        *,
        object_id: str,
        terminal_id: str,
        resource_version: int,
        config: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        response = self.session.post(
            f"{self.base_url}/api/objects/{object_id}/updates",
            json={
                "resourceVersion": resource_version,
                "terminalId": terminal_id,
                "config": config,
            },
            timeout=self.timeout,
        )
        return response.status_code, _safe_json(response)


def _safe_json(response: requests.Response) -> Any:
    try:
        return response.json()
    except (ValueError, json.JSONDecodeError):
        return {"rawText": response.text}


def execute_sequence(client: ReplayClient, sequence: dict[str, Any]) -> list[dict[str, Any]]:
    """执行脚本，返回每个 HTTP 请求一条的完整记录（含重试与拉取）。"""
    records: list[dict[str, Any]] = []
    request_seq = 0

    for step in sorted(sequence["steps"], key=lambda item: (item["logicalTime"], item["seq"])):
        common = {
            "stepSeq": step["seq"],
            "logicalTime": step["logicalTime"],
            "objectId": step["objectId"],
            "terminalId": step["terminalId"],
            "note": step.get("note", ""),
        }

        if step["kind"] == "refetch":
            request_seq += 1
            obj = client.get_object(step["objectId"])
            records.append(
                {
                    "requestSeq": request_seq,
                    **common,
                    "kind": "refetch",
                    "submittedVersion": None,
                    "httpStatus": 200,
                    "currentVersion": obj.get("resourceVersion"),
                    "responseVersion": obj.get("resourceVersion"),
                    "decisionId": None,
                    "auditId": None,
                    "fingerprint": (obj.get("summary") or {}).get("fingerprint"),
                }
            )
            continue

        # 主提交
        request_seq += 1
        status, body = client.send_update(
            object_id=step["objectId"],
            terminal_id=step["terminalId"],
            resource_version=step["resourceVersion"],
            config=step["config"],
        )
        record = _update_record(
            request_seq=request_seq,
            common=common,
            kind="update_primary",
            submitted_version=step["resourceVersion"],
            status=status,
            body=body,
            retry_of_step=None,
        )
        records.append(record)

        # 冲突后的真实重试协议：重新拉取 -> 用当前版本原样重提
        if status == 409 and step.get("retryOnConflict"):
            current = client.get_object(step["objectId"])
            current_version = current["resourceVersion"]
            request_seq += 1
            retry_status, retry_body = client.send_update(
                object_id=step["objectId"],
                terminal_id=step["terminalId"],
                resource_version=current_version,
                config=step["config"],
            )
            records.append(
                _update_record(
                    request_seq=request_seq,
                    common=common,
                    kind="update_retry",
                    submitted_version=current_version,
                    status=retry_status,
                    body=retry_body,
                    retry_of_step=step["seq"],
                    refetch_version=current_version,
                )
            )

    return records


def _update_record(
    *,
    request_seq: int,
    common: dict[str, Any],
    kind: str,
    submitted_version: Any,
    status: int,
    body: Any,
    retry_of_step: int | None,
    refetch_version: int | None = None,
) -> dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    return {
        "requestSeq": request_seq,
        **common,
        "kind": kind,
        "submittedVersion": submitted_version,
        "httpStatus": status,
        "decisionId": body.get("decisionId") or error.get("decisionId"),
        "auditId": error.get("auditId"),
        "currentVersion": error.get("currentVersion"),
        "previousVersion": body.get("previousVersion"),
        "responseVersion": body.get("resourceVersion"),
        "fingerprint": (body.get("summary") or {}).get("fingerprint"),
        "retryOfStep": retry_of_step,
        "refetchVersion": refetch_version,
        "businessCode": error.get("code"),
    }


def verify_against_expected(
    sequence: dict[str, Any], records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """把真实记录与种子推演的预期逐条对齐，返回不一致清单（空即完全一致）。"""
    mismatches: list[dict[str, Any]] = []
    for step in sorted(sequence["steps"], key=lambda item: item["seq"]):
        actual = [r for r in records if r["stepSeq"] == step["seq"]]
        expected = step["expected"]
        if expected["kind"] == "refetch":
            if len(actual) != 1:
                mismatches.append({"stepSeq": step["seq"], "problem": f"refetch 实际请求数 {len(actual)}"})
                continue
            got = actual[0]
            if got["httpStatus"] != expected["httpStatus"]:
                mismatches.append(
                    {"stepSeq": step["seq"], "field": "httpStatus",
                     "expected": expected["httpStatus"], "actual": got["httpStatus"]}
                )
            if got["currentVersion"] != expected["currentVersion"]:
                mismatches.append(
                    {"stepSeq": step["seq"], "field": "currentVersion",
                     "expected": expected["currentVersion"], "actual": got["currentVersion"]}
                )
            continue

        expected_attempts = expected["attempts"]
        update_actual = [r for r in actual if r["kind"] in ("update_primary", "update_retry")]
        if len(update_actual) != len(expected_attempts):
            mismatches.append(
                {
                    "stepSeq": step["seq"],
                    "problem": f"更新尝试数不符：预期 {len(expected_attempts)}，实际 {len(update_actual)}",
                }
            )
            continue
        for exp_attempt, got in zip(expected_attempts, update_actual):
            if got["httpStatus"] != exp_attempt["httpStatus"]:
                mismatches.append(
                    {"stepSeq": step["seq"], "attempt": exp_attempt["attempt"], "field": "httpStatus",
                     "expected": exp_attempt["httpStatus"], "actual": got["httpStatus"]}
                )
            if got["submittedVersion"] != exp_attempt["submittedVersion"]:
                mismatches.append(
                    {"stepSeq": step["seq"], "attempt": exp_attempt["attempt"], "field": "submittedVersion",
                     "expected": exp_attempt["submittedVersion"], "actual": got["submittedVersion"]}
                )
            expected_current = exp_attempt["currentVersionAtDecision"]
            actual_current = got["currentVersion"] if exp_attempt["httpStatus"] == 409 else got.get("previousVersion")
            if actual_current != expected_current:
                mismatches.append(
                    {"stepSeq": step["seq"], "attempt": exp_attempt["attempt"],
                     "field": "currentVersion", "expected": expected_current,
                     "actual": actual_current}
                )
            if got["responseVersion"] != exp_attempt["effectiveVersion"] and exp_attempt["httpStatus"] == 200:
                mismatches.append(
                    {"stepSeq": step["seq"], "attempt": exp_attempt["attempt"], "field": "effectiveVersion",
                     "expected": exp_attempt["effectiveVersion"], "actual": got["responseVersion"]}
                )
            if exp_attempt["httpStatus"] == 409 and not got.get("auditId"):
                mismatches.append(
                    {"stepSeq": step["seq"], "attempt": exp_attempt["attempt"],
                     "problem": "409 响应缺少 auditId，无法与冲突审计条目一一对应"}
                )
    return mismatches


def expected_final_versions(sequence: dict[str, Any]) -> dict[str, int]:
    final_versions: dict[str, int] = {}
    for step in sorted(sequence["steps"], key=lambda item: item["seq"]):
        final_versions[step["objectId"]] = step["expected"]["serverVersionAfter"]
    return final_versions


def build_summary(
    sequence: dict[str, Any],
    records: list[dict[str, Any]],
    final_objects: list[dict[str, Any]],
    mismatches: list[dict[str, Any]],
) -> dict[str, Any]:
    update_records = [r for r in records if r["kind"] in ("update_primary", "update_retry")]
    accepted = [r for r in update_records if r["httpStatus"] == 200]
    conflicts = [r for r in update_records if r["httpStatus"] == 409]
    invalid = [r for r in update_records if r["httpStatus"] >= 400 and r["httpStatus"] != 409]
    retries = [r for r in records if r["kind"] == "update_retry"]
    retry_succeeded = [r for r in retries if r["httpStatus"] == 200]
    retry_failed = [r for r in retries if r["httpStatus"] != 200]
    refetches = [r for r in records if r["kind"] == "refetch"]

    final_versions = {obj["objectId"]: obj["resourceVersion"] for obj in final_objects}
    expected_versions = expected_final_versions(sequence)

    # 最终内容必须等于该对象最后一次成功写入的配置指纹。
    content_checks: list[dict[str, Any]] = []
    consistent = True
    for obj in final_objects:
        oid = obj["objectId"]
        accepted_for_obj = [r for r in accepted if r["objectId"] == oid]
        last_success = accepted_for_obj[-1] if accepted_for_obj else None
        current_fp = (obj.get("summary") or {}).get("fingerprint")
        last_fp = last_success["fingerprint"] if last_success else None
        matches = last_fp is None or current_fp == last_fp
        consistent = consistent and matches
        content_checks.append(
            {
                "objectId": oid,
                "finalVersion": obj["resourceVersion"],
                "finalFingerprint": current_fp,
                "lastSuccessfulDecisionId": last_success["decisionId"] if last_success else None,
                "lastSuccessfulRequestSeq": last_success["requestSeq"] if last_success else None,
                "lastSuccessfulFingerprint": last_fp,
                "matchesLastSuccess": matches,
            }
        )

    return {
        "seed": sequence["seed"],
        "stepCount": sequence["stepCount"],
        "totalHttpRequests": len(records),
        "updateRequests": len(update_records),
        "acceptedCount": len(accepted),
        "conflictCount": len(conflicts),
        "invalidParamCount": len(invalid),
        "refetchCount": len(refetches),
        "retryCount": len(retries),
        "retrySucceededCount": len(retry_succeeded),
        "retryFailedCount": len(retry_failed),
        "finalVersions": final_versions,
        "expectedFinalVersions": expected_versions,
        "versionsMatchExpected": final_versions == expected_versions,
        "finalContentConsistent": consistent,
        "contentChecks": content_checks,
        "verdictMismatchCount": len(mismatches),
        "replayDeterministicAgainstSeed": len(mismatches) == 0
        and final_versions == expected_versions,
    }


def run_replay(
    *,
    base_url: str = "http://127.0.0.1:8765",
    seed: int = DEFAULT_SEED,
    data_dir: str | Path | None = None,
    write_files: bool = True,
    client: ReplayClient | None = None,
) -> dict[str, Any]:
    """生成种子序列 -> 回放 -> 校验 -> 写出 sequence/replay_result JSON。"""
    data_path = resolve_data_dir(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    sequence = generate_sequence(seed)
    if write_files:
        (data_path / SEQUENCE_FILENAME).write_text(
            json.dumps(sequence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    replay_client = client or ReplayClient(base_url)
    replay_client.wait_for_health()
    records = execute_sequence(replay_client, sequence)

    final_objects = replay_client.session.get(
        f"{replay_client.base_url}/api/objects", timeout=replay_client.timeout
    ).json()
    if isinstance(final_objects, dict) and "objects" in final_objects:
        final_objects = final_objects["objects"]

    mismatches = verify_against_expected(sequence, records)
    summary = build_summary(sequence, records, final_objects, mismatches)
    result = {
        "executedAt": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "baseUrl": replay_client.base_url,
        "sequenceFile": SEQUENCE_FILENAME,
        "summary": summary,
        "records": records,
        "mismatches": mismatches,
    }
    if write_files:
        (data_path / REPLAY_RESULT_FILENAME).write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return result


def format_summary(result: dict[str, Any]) -> str:
    summary = result["summary"]
    lines = [
        "=" * 72,
        f"固定种子回放裁决摘要（seed={summary['seed']}）",
        "=" * 72,
        f"脚本步骤数: {summary['stepCount']}  实际 HTTP 请求数: {summary['totalHttpRequests']}",
        f"成功受理(200): {summary['acceptedCount']}   冲突拒绝(409): {summary['conflictCount']}"
        f"   参数错误(400): {summary['invalidParamCount']}   重新拉取: {summary['refetchCount']}",
        f"冲突后重试: {summary['retryCount']} 次，成功 {summary['retrySucceededCount']}，"
        f"仍冲突 {summary['retryFailedCount']}",
        "-" * 72,
        "最终各对象版本:",
    ]
    for oid, version in summary["finalVersions"].items():
        expected = summary["expectedFinalVersions"].get(oid)
        mark = "OK" if version == expected else f"MISMATCH(expected {expected})"
        lines.append(f"  - {oid:<16} resourceVersion={version:<3} [{mark}]")
    lines.append("-" * 72)
    for check in summary["contentChecks"]:
        mark = "一致" if check["matchesLastSuccess"] else "不一致!"
        lines.append(
            f"  内容核对 {check['objectId']}: 最终 v{check['finalVersion']} 与最后成功写入 "
            f"{check['lastSuccessfulDecisionId']} 指纹 {mark}"
        )
    lines.append("-" * 72)
    mismatch_count = summary["verdictMismatchCount"]
    verdict_line = "全部一致" if mismatch_count == 0 else f"{mismatch_count} 处不一致"
    lines.append(f"逐条裁决与种子预期比对: {verdict_line}")
    lines.append(
        f"回放可复现性(同 seed 逐条一致): {'通过' if summary['replayDeterministicAgainstSeed'] else '未通过'}"
    )
    lines.append("=" * 72)
    return "\n".join(lines)
