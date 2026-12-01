"""与生成器真值逐条核对：条文标识、版本、事件类型与论元、归属/歧义。"""
from __future__ import annotations

import json
from typing import Dict, List, Optional


def _sorted_ids(ids) -> List[str]:
    return sorted(ids or [])


def verify_against_truth(result: dict, truth: dict) -> dict:
    truth_refs = truth["references"]
    truth_events = truth["events"]
    out_refs = result["references"]
    out_events = result["events"]

    out_ref_key = {(r["paragraph_id"], r["start"]): r for r in out_refs}
    out_ev_key = {(e["paragraph_id"], e["trigger"]["start"]): e for e in out_events}
    truth_ev_by_id = {e["event_id"]: e for e in truth_events}
    out_ev_by_id = {e["event_id"]: e for e in out_events}

    # 输出事件 ID -> 真值事件 ID（按段落+触发偏移对齐）
    out_to_truth_ev: Dict[str, str] = {}
    for te in truth_events:
        oe = out_ev_key.get((te["paragraph_id"], te["trigger"]["start"]))
        if oe:
            out_to_truth_ev[oe["event_id"]] = te["event_id"]

    mismatches: List[Dict] = []
    stats = {
        "refs_total": len(truth_refs),
        "refs_aligned": 0,
        "article_correct": 0,
        "version_correct": 0,
        "attribution_correct": 0,
        "basis_correct": 0,
        "ambiguity_label_correct": 0,
        "ambiguity_cases": 0,
        "events_total": len(truth_events),
        "events_aligned": 0,
        "event_type_correct": 0,
        "arg_checks_total": 0,
        "arg_checks_correct": 0,
        "extra_output_refs": 0,
        "extra_output_events": 0,
    }

    aligned_out_ref_keys = set()
    for tr in truth_refs:
        key = (tr["paragraph_id"], tr["start"])
        orf = out_ref_key.get(key)
        if orf is None:
            # 退化对齐：同段同原文
            cand = [r for r in out_refs
                    if r["paragraph_id"] == tr["paragraph_id"] and r["raw"] == tr["raw"]]
            orf = cand[0] if cand else None
        if orf is None:
            mismatches.append({
                "kind": "reference_missing",
                "ref_key": tr["ref_key"], "paragraph_id": tr["paragraph_id"],
                "raw": tr["raw"], "snippet": _snippet(result, tr["paragraph_id"], tr["start"]),
                "expected": _truth_ref_summary(tr), "actual": None,
            })
            continue
        stats["refs_aligned"] += 1
        aligned_out_ref_keys.add((orf["paragraph_id"], orf["start"]))
        problems = []

        # 1) 条文标识（法规 + 条/款/区间）
        art_ok = (
            orf["law"]["law_id"] == tr.get("law_id")
            and (tr.get("law_token") is None
                 or (orf["law"]["law_token"] or "") == tr.get("law_token"))
            and orf["article"]["article_no"] == tr.get("article_no")
            and orf["article"]["paragraph_no"] == tr.get("paragraph_no")
            and orf["article"]["range_end"] == tr.get("range_end")
        )
        if art_ok:
            stats["article_correct"] += 1
        else:
            problems.append({
                "field": "article",
                "expected": {"law_id": tr.get("law_id"), "law_token": tr.get("law_token"),
                             "article_no": tr.get("article_no"), "paragraph_no": tr.get("paragraph_no"),
                             "range_end": tr.get("range_end"), "article_key": tr.get("article_key")},
                "actual": {"law_id": orf["law"]["law_id"], "law_token": orf["law"]["law_token"],
                           "article_no": orf["article"]["article_no"],
                           "paragraph_no": orf["article"]["paragraph_no"],
                           "range_end": orf["article"]["range_end"],
                           "article_key": orf["article"]["article_key"]},
            })

        # 2) 版本消歧
        ver_ok, ver_detail = _compare_version(tr, orf["version"])
        if ver_ok:
            stats["version_correct"] += 1
        else:
            problems.append({"field": "version", "expected": ver_detail["expected"],
                             "actual": ver_detail["actual"]})

        # 3) 归属 / 歧义
        attr_ok, attr_detail = _compare_attribution(tr, orf, out_to_truth_ev)
        if tr["attribution_event"] == "歧义":
            stats["ambiguity_cases"] += 1
            if orf["attribution"]["event_id"] == "歧义":
                stats["ambiguity_label_correct"] += 1
        if attr_ok:
            stats["attribution_correct"] += 1
        else:
            problems.append({"field": "attribution", "expected": attr_detail["expected"],
                             "actual": attr_detail["actual"]})
        basis_expected = tr.get("expected_basis")
        basis_actual = orf["attribution"].get("basis")
        if basis_expected and basis_actual == basis_expected:
            stats["basis_correct"] += 1
        elif basis_expected:
            problems.append({"field": "basis", "expected": basis_expected,
                             "actual": basis_actual})

        if problems:
            mismatches.append({
                "kind": "reference_mismatch",
                "ref_key": tr["ref_key"], "ref_id": orf["ref_id"],
                "paragraph_id": tr["paragraph_id"], "start": tr["start"], "end": tr["end"],
                "raw": tr["raw"],
                "snippet": _snippet(result, tr["paragraph_id"], tr["start"]),
                "problems": problems,
            })

    # 输出中多余的引用
    for r in out_refs:
        if (r["paragraph_id"], r["start"]) not in aligned_out_ref_keys:
            stats["extra_output_refs"] += 1
            mismatches.append({
                "kind": "reference_extra",
                "ref_id": r["ref_id"], "paragraph_id": r["paragraph_id"],
                "start": r["start"], "raw": r["raw"],
                "snippet": _snippet(result, r["paragraph_id"], r["start"]),
                "expected": None,
                "actual": {"ref_id": r["ref_id"], "article_key": r["article"]["article_key"],
                           "version": r["version"]["version_id"],
                           "attribution": r["attribution"]["event_id"]},
            })

    # 事件类型与论元
    aligned_out_ev_keys = set()
    for te in truth_events:
        oe = out_ev_key.get((te["paragraph_id"], te["trigger"]["start"]))
        if oe is None:
            stats["events_total"]  # noqa
            mismatches.append({
                "kind": "event_missing",
                "event_id": te["event_id"], "paragraph_id": te["paragraph_id"],
                "trigger": te["trigger"]["raw"],
                "snippet": _snippet(result, te["paragraph_id"], te["trigger"]["start"]),
                "expected": _truth_event_summary(te), "actual": None,
            })
            continue
        stats["events_aligned"] += 1
        aligned_out_ev_keys.add((oe["paragraph_id"], oe["trigger"]["start"]))
        ev_problems = []
        if oe["type"] == te["type"]:
            stats["event_type_correct"] += 1
        else:
            ev_problems.append({"field": "type", "expected": te["type"], "actual": oe["type"]})

        for role in ("subject", "action", "object", "time"):
            ta = te["arguments"].get(role)
            oa = oe["arguments"].get(role)
            if ta is None:
                continue
            stats["arg_checks_total"] += 1
            ok = _arg_equal(role, ta, oa)
            if ok:
                stats["arg_checks_correct"] += 1
            else:
                ev_problems.append({
                    "field": f"argument.{role}",
                    "expected": _arg_brief(ta), "actual": _arg_brief(oa) if oa else None,
                })
        if ev_problems:
            mismatches.append({
                "kind": "event_mismatch",
                "event_id": te["event_id"], "out_event_id": oe["event_id"],
                "paragraph_id": te["paragraph_id"],
                "trigger": te["trigger"]["raw"],
                "snippet": _snippet(result, te["paragraph_id"], te["trigger"]["start"]),
                "problems": ev_problems,
            })

    for e in out_events:
        if (e["paragraph_id"], e["trigger"]["start"]) not in aligned_out_ev_keys:
            stats["extra_output_events"] += 1
            mismatches.append({
                "kind": "event_extra",
                "event_id": e["event_id"], "paragraph_id": e["paragraph_id"],
                "trigger": e["trigger"]["raw"], "type": e["type"],
                "snippet": _snippet(result, e["paragraph_id"], e["trigger"]["start"]),
                "expected": None,
                "actual": {"event_id": e["event_id"], "type": e["type"]},
            })

    def pct(a, b):
        return round(100.0 * a / b, 2) if b else 0.0

    report = {
        "all_passed": not mismatches,
        "stats": stats,
        "rates": {
            "reference_article_accuracy": pct(stats["article_correct"], stats["refs_total"]),
            "version_disambiguation_accuracy": pct(stats["version_correct"], stats["refs_total"]),
            "attribution_accuracy": pct(stats["attribution_correct"], stats["refs_total"]),
            "basis_accuracy": pct(stats["basis_correct"], stats["refs_total"]),
            "ambiguity_label_accuracy": pct(stats["ambiguity_label_correct"],
                                            stats["ambiguity_cases"]),
            "event_type_accuracy": pct(stats["event_type_correct"], stats["events_total"]),
            "argument_accuracy": pct(stats["arg_checks_correct"], stats["arg_checks_total"]),
            "reference_alignment_rate": pct(stats["refs_aligned"], stats["refs_total"]),
            "event_alignment_rate": pct(stats["events_aligned"], stats["events_total"]),
        },
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }
    return report


def _compare_version(tr: dict, v: dict):
    ts = tr.get("expected_version_status", "resolved")
    if ts == "unmapped":
        ok = v["status"] == "no_provision" and not v.get("version_id")
        return ok, {"expected": {"status": "unmapped_law", "version": None},
                     "actual": {"status": v["status"], "version": v.get("version_id")}}
    if ts == "version_conflict":
        ok = v["status"] == "version_conflict" and _sorted_ids(
            [c["version_id"] for c in v.get("candidates", [])]) == _sorted_ids(
            tr.get("expected_candidates"))
        return ok, {"expected": {"status": "version_conflict",
                                 "candidates": _sorted_ids(tr.get("expected_candidates"))},
                     "actual": {"status": v["status"],
                                "candidates": _sorted_ids([c["version_id"] for c in v.get("candidates", [])])}}
    if ts == "version_undetermined":
        ok = v["status"] == "version_undetermined" and _sorted_ids(
            [c["version_id"] for c in v.get("candidates", [])]) == _sorted_ids(
            tr.get("expected_candidates"))
        return ok, {"expected": {"status": "version_undetermined",
                                 "candidates": _sorted_ids(tr.get("expected_candidates"))},
                     "actual": {"status": v["status"],
                                "candidates": _sorted_ids([c["version_id"] for c in v.get("candidates", [])])}}
    expected_ver = tr.get("expected_version")
    ok = v["status"] == "resolved" and v.get("version_id") == expected_ver
    return ok, {"expected": {"status": "resolved", "version": expected_ver},
                "actual": {"status": v["status"], "version": v.get("version_id"),
                           "candidates": [c["version_id"] for c in v.get("candidates", [])]}}


def _compare_attribution(tr: dict, orf: dict, out_to_truth_ev: Dict[str, str]):
    expected = tr["attribution_event"]
    actual = orf["attribution"]
    if expected == "歧义":
        if actual["event_id"] != "歧义":
            return False, {"expected": "歧义", "actual": actual["event_id"]}
        out_cand_truth = set()
        for c in actual.get("candidates", []):
            mapped = out_to_truth_ev.get(c["event_id"], c["event_id"])
            out_cand_truth.add(mapped)
        exp_cand = set(tr.get("candidate_events", []))
        ok = exp_cand.issubset(out_cand_truth) and len(out_cand_truth) >= len(exp_cand)
        return ok, {"expected": "歧义+候选 " + json.dumps(_sorted_ids(exp_cand), ensure_ascii=False),
                    "actual": "歧义+候选 " + json.dumps(_sorted_ids(out_cand_truth), ensure_ascii=False)}
    mapped = out_to_truth_ev.get(actual["event_id"], actual["event_id"]) if actual["event_id"] != "歧义" else "歧义"
    ok = mapped == expected
    return ok, {"expected": expected, "actual": f"{actual['event_id']}→{mapped} ({actual['basis']})"}


def _arg_equal(role: str, ta: dict, oa: Optional[dict]) -> bool:
    if oa is None:
        return False
    if ta.get("raw") != oa.get("raw"):
        return False
    if ta.get("start") != oa.get("start") or ta.get("end") != oa.get("end"):
        return False
    if role == "time":
        if ta.get("value") != oa.get("value"):
            return False
        if ta.get("time_kind") != oa.get("time_kind"):
            return False
        ta_anchor = (ta.get("anchor") or {}).get("start")
        oa_anchor = (oa.get("anchor") or {}).get("start")
        if ta_anchor is not None and ta_anchor != oa_anchor:
            return False
    else:
        if ta.get("value", ta.get("raw")) != oa.get("value", oa.get("raw")):
            return False
    return True


def _arg_brief(a: dict) -> dict:
    return {"raw": a.get("raw"), "span": [a.get("start"), a.get("end")],
            "value": a.get("value"), "time_kind": a.get("time_kind"),
            "anchor": a.get("anchor")}


def _truth_ref_summary(tr: dict) -> dict:
    return {"ref_key": tr["ref_key"], "raw": tr["raw"], "article_key": tr.get("article_key"),
            "version": tr.get("expected_version"),
            "attribution": tr.get("attribution_event")}


def _truth_event_summary(te: dict) -> dict:
    return {"event_id": te["event_id"], "type": te["type"],
            "trigger": te["trigger"], "arguments": te["arguments"]}


def _snippet(result: dict, pid: str, pos: int, radius: int = 45) -> str:
    para = next((p for p in result.get("paragraphs", []) if p["paragraph_id"] == pid), None)
    if para is None:
        return ""
    text = para["text"]
    lo, hi = max(0, pos - radius), min(len(text), pos + radius)
    return text[lo:hi].replace("\n", " ")


def render_report(report: dict) -> str:
    s = report["stats"]
    r = report["rates"]
    lines = []
    lines.append("=" * 78)
    lines.append("核对报告（输出 result.json vs 生成器 compile_truth.json）")
    lines.append("=" * 78)
    lines.append(f"引用总数 {s['refs_total']}，对齐 {s['refs_aligned']} "
                 f"（对齐率 {r['reference_alignment_rate']}%）；"
                 f"事件总数 {s['events_total']}，对齐 {s['events_aligned']} "
                 f"（{r['event_alignment_rate']}%）")
    lines.append("-" * 78)
    lines.append(f"[1] 条文标识（法规/条/款/区间）正确：{s['article_correct']}/{s['refs_total']} "
                 f"→ 准确率 {r['reference_article_accuracy']}%")
    lines.append(f"[2] 版本消歧正确：{s['version_correct']}/{s['refs_total']} "
                 f"→ 准确率 {r['version_disambiguation_accuracy']}%")
    lines.append(f"[3] 引用归属正确：{s['attribution_correct']}/{s['refs_total']} "
                 f"→ 准确率 {r['attribution_accuracy']}%")
    lines.append(f"    归属依据（共现/共指/作用域/歧义）正确：{s['basis_correct']}/{s['refs_total']} "
                 f"→ {r['basis_accuracy']}%")
    lines.append(f"    其中归属歧义标注一致：{s['ambiguity_label_correct']}/{s['ambiguity_cases']}")
    lines.append(f"[4] 事件类型正确：{s['event_type_correct']}/{s['events_total']} "
                 f"→ {r['event_type_accuracy']}%")
    lines.append(f"[5] 四类论元逐项正确：{s['arg_checks_correct']}/{s['arg_checks_total']} "
                 f"→ {r['argument_accuracy']}%")
    lines.append(f"[6] 多余输出：引用 {s['extra_output_refs']} 条，事件 {s['extra_output_events']} 个")
    lines.append("-" * 78)
    if report["mismatch_count"] == 0:
        lines.append("✅ 全部条目与真值一致，无不匹配项。")
    else:
        lines.append(f"❌ 共 {report['mismatch_count']} 个不匹配/待定位条目：")
        for i, m in enumerate(report["mismatches"], 1):
            lines.append(f"\n[{i}] {m['kind']} {m.get('ref_key') or m.get('ref_id') or m.get('event_id')} "
                          f"@ {m.get('paragraph_id')} offset={m.get('start', m.get('trigger', {}))}")
            lines.append(f"    原文片段：…{m.get('snippet', '')}…")
            for prob in m.get("problems", []):
                lines.append(f"    - 字段 {prob['field']}：期望 {json.dumps(prob['expected'], ensure_ascii=False)}")
                lines.append(f"             实际 {json.dumps(prob['actual'], ensure_ascii=False)}")
    lines.append("=" * 78)
    return "\n".join(lines)
