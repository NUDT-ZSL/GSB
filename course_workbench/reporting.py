"""Stable on-disk reports for ranking, recall evidence, conflicts, and coverage."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Dict, Iterable, List, Sequence


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def query_report(ranking: dict) -> dict:
    return {
        "schema_version": "1.0",
        "requests": [request["query"] for request in ranking["requests"]],
    }


def coverage_report(ranking: dict) -> dict:
    requests = []
    for request in ranking["requests"]:
        coverage = request["coverage"]
        requests.append(
            {
                "request_id": request["request_id"],
                "student_id": request["student_id"],
                "status": request["status"],
                "candidate_count": coverage["candidate_count"],
                "coverage_status": coverage["status"],
                "summary": coverage["summary"],
                "demand_elements": coverage["demand_elements"],
                "covered_elements": coverage["covered_elements"],
                "gaps": coverage["gaps"],
            }
        )
    total_gaps = sum(len(item["gaps"]) for item in requests)
    requests_with_gaps = sum(1 for item in requests if item["gaps"])
    return {
        "schema_version": "1.0",
        "summary": {
            "requests": len(requests),
            "requests_with_gaps": requests_with_gaps,
            "total_gap_elements": total_gaps,
        },
        "requests": requests,
    }


def recall_conflict_report(ranking: dict) -> dict:
    requests = []
    for request in ranking["requests"]:
        routes = request["route_recall"]
        candidates = []
        for candidate in request.get("candidates", []):
            candidates.append(
                {
                    "rank": candidate["rank"],
                    "course_id": candidate["course_id"],
                    "name": candidate["name"],
                    "final_score": candidate["final_score"],
                    "route_sources": candidate["route_sources"],
                    "route_evidence": candidate["route_evidence"],
                    "conflict_flagged": candidate["conflict_flagged"],
                    "conflict_reasons": [
                        {"type": conflict["type"], "reason": conflict["reason"]}
                        for conflict in candidate["conflicts"]
                    ],
                    "conflict_disposition": candidate["conflict_disposition"],
                }
            )
        requests.append(
            {
                "request_id": request["request_id"],
                "student_id": request["student_id"],
                "status": request["status"],
                "error_codes": request.get("error_codes", []),
                "route_recall": {
                    route: {
                        "limit": detail["limit"],
                        "matched_count": detail["matched_count"],
                        "selected_count": detail["selected_count"],
                        "truncated_count": detail["truncated_count"],
                        "truncation_occurred": detail["truncation_occurred"],
                        "selected_course_ids": [
                            item["course_id"] for item in detail["candidates"]
                        ],
                    }
                    for route, detail in routes.items()
                },
                "candidates": candidates,
                "coverage_gaps": request["coverage"]["gaps"],
                "coverage_summary": request["coverage"]["summary"],
            }
        )
    return {
        "schema_version": "1.0",
        "summary": {
            "requests": len(requests),
            "candidates": sum(len(item["candidates"]) for item in requests),
            "conflict_candidates": sum(
                1
                for item in requests
                for candidate in item["candidates"]
                if candidate["conflict_flagged"]
            ),
            "route_truncations": sum(
                1
                for item in requests
                for route in item["route_recall"].values()
                if route["truncation_occurred"]
            ),
        },
        "requests": requests,
    }


def write_candidate_csv(path: Path, ranking: dict) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "request_id",
                "student_id",
                "rank",
                "course_id",
                "course_name",
                "final_score",
                "route_sources",
                "preference_match",
                "prerequisite_fit",
                "capacity_fit",
                "recall_component",
                "conflict_penalty",
                "conflicts",
            ]
        )
        for request in ranking["requests"]:
            for candidate in request.get("candidates", []):
                breakdown = candidate["score_breakdown"]
                writer.writerow(
                    [
                        request["request_id"],
                        request["student_id"],
                        candidate["rank"],
                        candidate["course_id"],
                        candidate["name"],
                        candidate["final_score"],
                        "|".join(candidate["route_sources"]),
                        breakdown["preference_match"],
                        breakdown["prerequisite_fit"],
                        breakdown["capacity_fit"],
                        breakdown["recall_component"],
                        breakdown["conflict_penalty"],
                        "|".join(conflict["type"] for conflict in candidate["conflicts"]),
                    ]
                )


def write_coverage_csv(path: Path, coverage: dict) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "request_id",
                "student_id",
                "coverage_status",
                "element_id",
                "element_type",
                "value",
                "description",
                "covered",
                "matched_candidate_count",
                "matched_candidate_ids",
                "reason",
            ]
        )
        for request in coverage["requests"]:
            for element in request["demand_elements"]:
                writer.writerow(
                    [
                        request["request_id"],
                        request["student_id"],
                        request["coverage_status"],
                        element["element_id"],
                        element["type"],
                        element["value"],
                        element["description"],
                        element["covered"],
                        element["matched_candidate_count"],
                        "|".join(element["matched_candidate_ids"]),
                        element["reason"],
                    ]
                )


def write_markdown_report(
    path: Path,
    ranking: dict,
    evaluation: dict,
    errors_payload: dict,
) -> None:
    lines: List[str] = [
        "# 选课召回覆盖与冲突标记报告",
        "",
        f"- 课程目录规模：{ranking['index_stats']['text']['documents']}",
        f"- 请求数量：{len(ranking['requests'])}",
        f"- 单路召回上限：{ranking['config']['route_limit']}",
        f"- 评估请求数：{evaluation['aggregate'].get('requests_evaluated', 0)}",
        f"- 业务错误数：{errors_payload.get('count', 0)}",
        "",
    ]
    for request in ranking["requests"]:
        query = request["query"]
        lines.extend(
            [
                f"## {request['request_id']} / {request['student_id']}",
                "",
                f"- 状态：`{request['status']}`",
                f"- 兴趣：{', '.join(item['canonical'] for item in query['interests']) or '无'}",
                f"- 目标课程：{', '.join(item['course_id'] for item in query['target_courses']) or '未识别'}",
                f"- 已修课程：{', '.join(query['completed_courses']) or '无'}",
                f"- 请求标记：{', '.join(flag['code'] for flag in query['flags']) or '无'}",
            ]
        )
        for route in ("text", "prereq", "time"):
            detail = request["route_recall"][route]
            lines.append(
                f"- {route} 路：命中 {detail['matched_count']}，选取 {detail['selected_count']}，"
                f"截断 {detail['truncated_count']}"
            )
        lines.extend(
            [
                "",
                "| 排名 | 课程 | 来源 | 总分 | 冲突 |",
                "|---:|---|---|---:|---|",
            ]
        )
        for candidate in request.get("candidates", []):
            conflicts = "、".join(
                conflict["type"] for conflict in candidate["conflicts"]
            ) or "无"
            lines.append(
                f"| {candidate['rank']} | {candidate['course_id']} {candidate['name']} "
                f"| {', '.join(candidate['route_sources'])} | {candidate['final_score']} | {conflicts} |"
            )
        lines.extend(["", f"- 覆盖缺口：{request['coverage']['summary']}"])
        if request["coverage"]["gaps"]:
            for gap in request["coverage"]["gaps"]:
                lines.append(f"  - `{gap['element_id']}` {gap['description']}：{gap['reason']}")
        lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def output_hashes(directory: Path, excluded: Iterable[str] = ()) -> Dict[str, str]:
    excluded_set = set(excluded)
    result: Dict[str, str] = {}
    for path in sorted(directory.glob("*")):
        if not path.is_file() or path.name in excluded_set:
            continue
        result[path.name] = file_sha256(path)
    return result

