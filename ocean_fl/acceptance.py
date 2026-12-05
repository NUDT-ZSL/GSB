"""验收自检：把任务验收三条主线固化为可执行检查。

  A. 固定种子事件流逐字节复现 + 固定画像预算/账目守恒；
  B. 构造的迟到/缺失样本逐条裁决与四类归因；
  C. 独立加权核算一致 + SQLite 中断续算与不中断运行逐轮一致。

`python main.py selftest` 与 `pytest` 都会调用本模块。
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import config as C
from .adjudication import rule_update
from .aggregation import weighted_aggregate
from .estimation import estimate_report
from .model import ReportEvent, StationProfile
from .persistence import connect, load_settled_rounds
from .pipeline import run_pipeline
from .scenario import build_scenario, serialize_event_stream
from .verification import independent_weighted_aggregate


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail, "evidence": self.evidence}


def _make_profile(rate: float = 1000.0, latency: float = 5.0,
                   ws: float = 0.0, we: float = 100.0,
                   prior: float = 0.9) -> StationProfile:
    return StationProfile(
        station_id="BUOY-T", tier="remote", tier_label="测试站",
        link_rate_bps=rate, avg_latency_s=latency,
        window_start_offset_s=ws, window_end_offset_s=we,
        prior_inclusion_ratio=prior, distance_km=300.0,
    )


def _make_event(*, complete: float = 100.0, start: float = 90.0,
                lost: bool = False, payload_valid: bool = True,
                size: int = 10_000, weight: int = 100,
                kind: str = "normal") -> ReportEvent:
    return ReportEvent(
        round_idx=0, station_id="BUOY-T", event_start_s=start,
        event_complete_s=complete, size_bytes=size, lost=lost,
        payload_valid=payload_valid, sample_weight=weight,
        vector=[1.0, 2.0, 3.0], outcome_kind=kind,
    )


def check_seed_reproducibility() -> CheckResult:
    first = build_scenario(C.SEED)
    second = build_scenario(C.SEED)
    bytes_a = serialize_event_stream(first.events)
    bytes_b = serialize_event_stream(second.events)
    other = build_scenario(C.SEED + 1)
    bytes_other = serialize_event_stream(other.events)
    ok = bytes_a == bytes_b and bytes_a != bytes_other
    return CheckResult(
        "seed_event_stream_byte_identical", ok,
        f"同种子事件流 {len(bytes_a)} 字节两次构建完全一致；异种子流不同",
        {"stream_bytes": len(bytes_a), "event_count": len(first.events),
         "sha256": __import__("hashlib").sha256(bytes_a).hexdigest()},
    )


def check_estimation_infeasible() -> CheckResult:
    station = _make_profile(rate=1000.0, latency=5.0, ws=0.0, we=100.0)
    ok_est = estimate_report(0, station, 50_000)
    bad_est = estimate_report(0, station, 200_000)
    ok = (
        ok_est.feasible
        and abs(ok_est.transfer_seconds - 55.0) < 1e-9
        and ok_est.earliest_complete_s == 55.0
        and not bad_est.feasible
        and "size_exceeds_window_capacity" in bad_est.infeasible_reasons
        and "eta_beyond_online_window" in bad_est.infeasible_reasons
    )
    return CheckResult(
        "estimation_eta_and_infeasible_reason", ok,
        "50KB/1000Bps+5s 预计完成 55s 可行；200KB 超出 100s 窗口可传输量 100KB 且 ETA 205s 越界",
        {"feasible_case": ok_est.to_jsonable() if hasattr(ok_est, "to_jsonable") else vars(ok_est),
         "infeasible_reasons": bad_est.infeasible_reasons},
    )


def check_constructed_adjudication() -> CheckResult:
    cases: list[tuple[str, dict[str, Any], str, bool]] = []
    base = dict(station_id="BUOY-T", selected=True, plan_reason=None, hist_ratio=0.9)

    def rule(**overrides: Any):
        params = dict(base)
        params.update(overrides)
        return rule_update(**params)

    r_on_time = rule(event=_make_event(complete=50.0))
    cases.append(("准时到达纳入", r_on_time.disposition == C.DISP_ON_TIME and r_on_time.included,
                  r_on_time.disposition))

    r_admit = rule(event=_make_event(complete=1260.0), hist_ratio=0.9)  # 迟到 60s
    cases.append(("小幅迟到+高历史比例补入",
                  r_admit.included and r_admit.disposition == C.DISP_ADMITTED_LATE,
                  r_admit.disposition))

    r_hist_block = rule(event=_make_event(complete=1260.0), hist_ratio=0.3)
    cases.append(("小幅迟到但历史比例不足->迟到超窗",
                  (not r_hist_block.included)
                  and r_hist_block.attribution_code == C.DISP_LATE_BEYOND,
                  r_hist_block.attribution_code or r_hist_block.disposition))

    r_late_block = rule(event=_make_event(complete=1450.0), hist_ratio=0.9)  # 迟到 250s
    cases.append(("迟到超容错上限->迟到超窗",
                  r_late_block.attribution_code == C.DISP_LATE_BEYOND,
                  r_late_block.attribution_code or ""))

    r_settled = rule(event=_make_event(complete=1560.0), hist_ratio=0.9)
    cases.append(("超过最终结算时刻->窗口已结算",
                  r_settled.attribution_code == C.DISP_WINDOW_SETTLED,
                  r_settled.attribution_code or ""))

    r_lost = rule(event=_make_event(lost=True, complete=300.0), hist_ratio=0.9)
    cases.append(("传输丢失->载荷缺失归因",
                  r_lost.attribution_code == C.DISP_PAYLOAD_MISSING,
                  r_lost.attribution_code or ""))

    r_no_payload = rule(event=_make_event(payload_valid=False, size=0), hist_ratio=0.9)
    cases.append(("空载荷->载荷缺失归因",
                  r_no_payload.attribution_code == C.DISP_PAYLOAD_MISSING,
                  r_no_payload.attribution_code or ""))

    r_budget = rule(event=_make_event(complete=50.0), selected=False,
                    plan_reason=C.PLAN_REASON_BUDGET, hist_ratio=0.9)
    cases.append(("预算排除站点事件->预算拒绝",
                  r_budget.attribution_code == C.DISP_BUDGET_REJECTED,
                  r_budget.attribution_code or ""))

    r_infeasible = rule(event=_make_event(complete=50.0), selected=False,
                        plan_reason=C.PLAN_REASON_INFEASIBLE, hist_ratio=0.9)
    cases.append(("不可行排除站点->窗口已结算归因",
                  r_infeasible.attribution_code == C.DISP_WINDOW_SETTLED,
                  r_infeasible.attribution_code or ""))

    failed = [name for name, ok, _ in cases if not ok]
    detail = "；".join(f"{name}:{code}{'✓' if ok else '✗'}" for name, ok, code in cases)
    return CheckResult(
        "constructed_late_missing_adjudication", not failed, detail,
        {"cases": [{"case": n, "ok": ok, "result": code} for n, ok, code in cases]},
    )


def check_weighted_aggregation() -> CheckResult:
    updates = [
        ("A", [1.0, 0.0], 3),
        ("B", [0.0, 2.0], 1),
    ]
    kernel = weighted_aggregate(0, "test", updates)
    baseline = independent_weighted_aggregate(updates)
    expected = [0.75, 0.5]
    ok_vec = all(abs(a - b) < 1e-12 for a, b in zip(kernel.vector, expected))
    ok_base = all(abs(a - b) < 1e-12 for a, b in zip(baseline["vector"], expected))
    zero_w = weighted_aggregate(0, "test", [("A", [1.0, 1.0], 0)])
    empty = weighted_aggregate(0, "test", [])
    ok_empty = (
        zero_w.empty and zero_w.vector is None and zero_w.empty_reason == "zero_total_weight"
        and empty.empty and empty.vector is None and empty.empty_reason == "no_effective_updates"
    )
    return CheckResult(
        "weighted_aggregate_and_explicit_empty",
        ok_vec and ok_base and ok_empty,
        f"加权结果={kernel.vector}（期望 [0.75,0.5]）；零权重/空集均显式 empty 且 vector=None",
        {"kernel_vector": kernel.vector, "baseline_vector": baseline["vector"],
         "zero_weight_reason": zero_w.empty_reason, "empty_reason": empty.empty_reason},
    )


def check_end_to_end_and_resume(tmp_dir: Path) -> list[CheckResult]:
    scenario = build_scenario(C.SEED)
    results: list[CheckResult] = []

    # ---- 连续不中断运行 ----
    full_db = tmp_dir / "full.db"
    full_out = tmp_dir / "full_out"
    full = run_pipeline(scenario, full_db, full_out, resume=False)
    records = full.records

    all_conservation = all(
        r["ledger"]["conservation_checks"]["conservation_ok"] for r in records
    )
    budget_ok = all(
        r["ledger"]["allocated_bytes"] <= r["ledger"]["budget_quota_bytes"] for r in records
    )
    unrecon_total = sum(
        r["ledger"]["budget_reconciliation"]["unreconciled_bytes"] for r in records
    )
    verify_ok = bool(full.verification and full.verification["all_rounds_verified"])
    results.append(CheckResult(
        "end_to_end_ledger_conservation",
        full.complete and all_conservation and budget_ok and unrecon_total == 0,
        f"{len(records)} 轮全部守恒；预算约束全部满足；对账不平合计 {unrecon_total} 字节；"
        f"独立核验 {'通过' if verify_ok else '失败'}",
        {"rounds": len(records), "unreconciled_total": unrecon_total,
         "verification_ok": verify_ok},
    ))

    # 生成场景中四类归因都应至少出现一次（验收样本覆盖度）
    attribution_seen = set()
    for r in records:
        attribution_seen.update(k for k, v in r["ledger"]["attribution_counts"].items() if v)
    required = {C.DISP_LATE_BEYOND, C.DISP_PAYLOAD_MISSING,
                C.DISP_WINDOW_SETTLED, C.DISP_BUDGET_REJECTED}
    missing_kinds = required - attribution_seen
    empty_rounds = [r["round_idx"] for r in records if r["final_aggregate"]["empty"]]
    results.append(CheckResult(
        "generated_stream_covers_all_attributions_and_empty_round",
        not missing_kinds and len(empty_rounds) >= 1,
        f"覆盖归因={sorted(attribution_seen)}；空聚合轮次={empty_rounds}",
        {"attribution_seen": sorted(attribution_seen), "empty_rounds": empty_rounds},
    ))

    # ---- 中断 5 轮后续算 ----
    int_db = tmp_dir / "interrupted.db"
    int_out = tmp_dir / "resume_out"
    first = run_pipeline(scenario, int_db, int_out, resume=False, stop_after=5, export=False)
    conn = connect(int_db)
    settled_after_stop = load_settled_rounds(conn)
    dup_rows = conn.execute(
        "SELECT round_idx, COUNT(*) c FROM station_rounds GROUP BY round_idx ORDER BY round_idx"
    ).fetchall()
    conn.close()

    second = run_pipeline(scenario, int_db, int_out, resume=True)
    conn = connect(int_db)
    settled_after_resume = load_settled_rounds(conn)
    row_counts = {
        int(r["round_idx"]): int(r["c"])
        for r in conn.execute(
            "SELECT round_idx, COUNT(*) c FROM station_rounds GROUP BY round_idx"
        ).fetchall()
    }
    rounds_table_count = conn.execute("SELECT COUNT(*) c FROM rounds").fetchone()["c"]
    ledger_table_count = conn.execute("SELECT COUNT(*) c FROM budget_ledger").fetchone()["c"]
    conn.close()

    expected_row_counts = {
        rc.round_idx: len(rc.candidates) for rc in scenario.rounds
    }
    no_duplication = all(row_counts.get(r) == n for r, n in expected_row_counts.items())

    full_by_idx = {r["round_idx"]: r for r in records}
    resumed_by_idx = {r["round_idx"]: r for r in second.records}
    mismatches: list[int] = []
    for idx in range(C.N_ROUNDS):
        a = json.dumps(full_by_idx[idx], sort_keys=True, ensure_ascii=False)
        b = json.dumps(resumed_by_idx[idx], sort_keys=True, ensure_ascii=False)
        if a != b:
            mismatches.append(idx)

    resume_ok = (
        first.complete is False and first.stopped_after == 5
        and settled_after_stop == list(range(5))
        and second.complete
        and settled_after_resume == list(range(C.N_ROUNDS))
        and rounds_table_count == C.N_ROUNDS
        and ledger_table_count == C.N_ROUNDS
        and no_duplication
        and not mismatches
    )
    results.append(CheckResult(
        "snapshot_resume_matches_uninterrupted_round_by_round",
        resume_ok,
        f"中断点已结算 {settled_after_stop}；续算后 {settled_after_resume}；"
        f"逐轮快照比对不一致轮次={mismatches or '无'}；station_rounds 无重复={no_duplication}",
        {"settled_after_stop": settled_after_stop,
         "settled_after_resume": settled_after_resume,
         "record_mismatch_rounds": mismatches,
         "row_counts": row_counts},
    ))
    return results


def run_acceptance_checks(*, write_report: bool = True) -> dict[str, Any]:
    checks: list[CheckResult] = [
        check_seed_reproducibility(),
        check_estimation_infeasible(),
        check_constructed_adjudication(),
        check_weighted_aggregation(),
    ]
    with tempfile.TemporaryDirectory(prefix="ocean_fl_accept_") as tmp:
        checks.extend(check_end_to_end_and_resume(Path(tmp)))

    report = {
        "schema": "ocean-fl-acceptance/v1",
        "all_passed": all(c.ok for c in checks),
        "passed": sum(1 for c in checks if c.ok),
        "total": len(checks),
        "checks": [c.to_dict() for c in checks],
    }
    if write_report:
        C.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        (C.OUTPUT_DIR / "acceptance_check.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return report


def print_acceptance_report(report: dict[str, Any]) -> None:
    print("=" * 72)
    print("海洋观测网络协调系统 — 验收自检")
    print("=" * 72)
    for check in report["checks"]:
        mark = "PASS" if check["ok"] else "FAIL"
        print(f"[{mark}] {check['name']}")
        print(f"       {check['detail']}")
    print("-" * 72)
    print(f"合计 {report['passed']}/{report['total']} 项通过；"
          f"总体结果：{'ALL PASS' if report['all_passed'] else 'HAS FAILURE'}")
    print("=" * 72)


def main() -> int:
    report = run_acceptance_checks()
    print_acceptance_report(report)
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
