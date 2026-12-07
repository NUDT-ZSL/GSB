"""Acceptance against truth embedded in the constructed sample set."""

from __future__ import annotations

import re


def test_embedded_truth_all_passes(truth):
    assert truth["all_passed"] is True
    assert truth["citations_passed"] == truth["citations_total"] == 13
    failed = [check["citation_id"] for check in truth["checks"] if not check["passed"]]
    assert failed == []


def test_gap_counts_match_embedded_expectations(truth, result):
    assert truth["gap_counts_check"] == {
        "doc_not_found": {"expected": 1, "actual": 1, "ok": True},
        "chain_time_broken": {"expected": 2, "actual": 2, "ok": True},
        "no_version_at_time": {"expected": 1, "actual": 1, "ok": True},
    }
    counts = result["gap_diagnostics"]["counts"]
    assert counts == {"doc_not_found": 1, "chain_time_broken": 2, "no_version_at_time": 1}
    first = result["gap_diagnostics"]["first_break"]
    assert first["chain_time_broken"]["first_break_record_id"] == "R11"
    assert first["no_version_at_time"]["first_break_record_id"] == "C10"
    assert first["doc_not_found"]["first_break_record_id"] == "C13"


def test_four_required_scenarios_covered(truth):
    for tag, check in truth["scenario_check"].items():
        assert check["ok"] is True, tag


def test_timeline_sorted_by_doc_id_and_interval(result):
    def natural_key(item):
        return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", item[0])], item[1]

    keys = [(row["doc_id"], row["effective_from"]) for row in result["timeline"]]
    assert keys == sorted(keys, key=natural_key)
    art_rent = [row for row in result["timeline"] if row["doc_id"] == "ART-RENT"]
    assert [row["version_no"] for row in art_rent] == ["v1", "v2", "v3"]
    assert art_rent[2]["effective_to"] is None and art_rent[2]["open_ended"] is True


def test_unconnectable_relations_have_endpoints(result):
    ids = {item["rel_id"] for item in result["unconnectable_relations"]}
    assert ids == {"R11", "R16", "R17"}
    for item in result["unconnectable_relations"]:
        assert item["rel_id"] and item["citing_interval"] and item["cited_candidate_intervals"]
        assert item["conflict_start"] and item["conflict_end"]
        assert item["connectable"] is False
    r11 = next(item for item in result["unconnectable_relations"] if item["rel_id"] == "R11")
    assert r11["citing_doc_id"] == "J15" and r11["cited_doc_id"] == "ART-GAP"


def test_c01_flagship_stale_chain_mismatch_and_support(verdict_by_id):
    c01 = verdict_by_id["C01"]
    assert c01["adjudicated_version"] == "v2"
    assert c01["chain_terminal_version"] == "v1"
    assert c01["chain_drift"] is True
    assert c01["consistency"] == "错版"
    assert c01["version_mismatch"] is True
    assert c01["interval_unconnectable"] is True
    assert c01["support"]["support_label"] == "支持"
    assert c01["suggestion"]["kind"] == "version_replace"
    assert c01["suggestion"]["target_version"] == "v2"
    assert c01["suggestion"]["interval_start"] == "2021-01-01"
    assert c01["suggestion"]["interval_end"] is None
    assert "版本错配优先" in c01["classification_priority_note"]
    hop_rels = [hop["rel_id"] for hop in c01["hops"]]
    assert hop_rels == ["R01", "R02"]
    assert c01["hops"][0]["matched_version"] == "v2"
    assert c01["hops"][1]["matched_version"] == "v1"


def test_boundary_switch_hops_flagged_but_resolved_by_half_open(verdict_by_id):
    c04 = verdict_by_id["C04"]
    r04 = next(hop for hop in c04["hops"] if hop["rel_id"] == "R04")
    assert r04["anomaly_flag"] == "boundary_switch_point"
    assert r04["matched_version"] == "v3"
    c05 = verdict_by_id["C05"]
    r06 = next(hop for hop in c05["hops"] if hop["rel_id"] == "R06")
    assert r06["anomaly_flag"] == "boundary_switch_point"
    assert r06["matched_version"] == "v2"
    assert [hop["rel_id"] for hop in c05["hops"]] == ["R05", "R06", "R07"]
    assert c05["adjudicated_version"] == "v3"
    assert c05["consistency"] == "错版"
    assert c05["support"]["support_label"] == "支持"


def test_broken_hop_does_not_skip_later_hop(verdict_by_id):
    c12 = verdict_by_id["C12"]
    assert c12["gap_cause"] == "chain_time_broken"
    assert c12["first_break_rel_id"] == "R13"
    assert [hop["rel_id"] for hop in c12["hops"]] == ["R12", "R13", "R14"]
    break_hop = next(hop for hop in c12["hops"] if hop["rel_id"] == "R13")
    assert break_hop["anomaly_flag"] == "outside_all_intervals"
    later = next(hop for hop in c12["hops"] if hop["rel_id"] == "R14")
    assert later["matched_version"] == "v1"
    assert later["anomaly_flag"] == "none"


def test_no_version_at_time_and_doc_missing(verdict_by_id):
    c10 = verdict_by_id["C10"]
    assert c10["gap_cause"] == "no_version_at_time"
    assert c10["adjudicated_version"] is None
    assert c10["chain_terminal_version"] == "v1"
    assert c10["suggestion"]["kind"] == "repair_version_gap"
    c13 = verdict_by_id["C13"]
    assert c13["gap_cause"] == "doc_not_found"
    assert c13["first_break_record_id"] == "C13"
    assert c13["suggestion"]["kind"] == "fix_doc_id"
    c11 = verdict_by_id["C11"]
    assert c11["gap_cause"] == "chain_time_broken"
    assert c11["first_break_rel_id"] == "R11"
    assert c11["interval_unconnectable"] is True


def test_partial_and_unsupported_coverage_cases(verdict_by_id):
    assert verdict_by_id["C02"]["support"]["support_label"] == "部分支持"
    assert verdict_by_id["C07"]["support"]["support_label"] == "部分支持"
    assert verdict_by_id["C03"]["support"]["support_label"] == "不支持"
    assert verdict_by_id["C03"]["suggestion"]["kind"] == "reword_required"
    c06 = verdict_by_id["C06"]
    assert c06["support"]["support_label"] == "不支持"
    assert "越界" in c06["support"]["support_reason"]
    assert c06["suggestion"]["kind"] == "fix_position"
    c09 = verdict_by_id["C09"]
    assert c09["support"]["support_label"] == "不支持"
    assert "正文为空" in c09["support"]["support_reason"]
    assert c09["suggestion"]["kind"] == "repair_text"
    c08 = verdict_by_id["C08"]
    assert c08["consistency"] == "错版"
    assert c08["support"]["support_label"] == "不支持"
    assert c08["suggestion"]["kind"] == "reword_required"
    assert c08["suggestion"]["requires_reword"] == 1 if isinstance(c08["suggestion"]["requires_reword"], int) else True


def test_suggestions_carry_version_interval_and_basis(result):
    for suggestion in result["revision_suggestions"]:
        assert suggestion["kind"]
        assert suggestion["action"]
        assert suggestion["hit_basis"]
    kinds = {item["citation_id"]: item["kind"] for item in result["revision_suggestions"]}
    assert kinds["C01"] == "version_replace"
    assert kinds["C05"] == "version_replace"
    assert kinds["C08"] == "reword_required"
    assert "C04" not in kinds
