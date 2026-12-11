from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from observatory_arbiter import (
    Amount,
    Arbiter,
    Loan,
    Request,
    Workload,
    arbitrate,
    load_namespace_config,
)
from observatory_arbiter.cli import main
from observatory_arbiter.loader import load_bundle


ROOT = Path(__file__).resolve().parents[1]


def platform(namespaces, capacity=(20, 40), **extra):
    raw = {
        "platform": {"cpu": capacity[0], "memory": capacity[1]},
        "namespaces": {
            name: {
                "base": {"cpu": base[0], "memory": base[1]},
                "limit": {"cpu": limit[0], "memory": limit[1]},
            }
            for name, base, limit in namespaces
        },
    }
    raw.update(extra)
    return load_namespace_config(raw)


def stable_report(report):
    payload = deepcopy(report)
    payload.pop("performance", None)
    return payload


def test_shuffled_input_is_bit_for_bit_deterministic():
    spec = platform(
        [
            ("A", (4, 8), (10, 20)),
            ("B", (8, 16), (12, 24)),
        ],
        capacity=(20, 40),
    )
    requests = [
        Request("r1", "A", Amount(3, 6), 0, 2, peak=True, source_index=1),
        Request("r2", "A", Amount(2, 4), 0, 2, peak=True, source_index=2),
        Request("r3", "B", Amount(2, 4), 1, 3, source_index=3),
        Request("r4", "B", Amount(1, 2), 6, 1, source_index=4),
    ]
    loans = [
        Loan(
            "l2",
            "B",
            "A",
            Amount(1, 2),
            1,
            5,
            reclaim_priority=4,
            workload_ids=("w2",),
            source_index=5,
        ),
        Loan(
            "l1",
            "B",
            "A",
            Amount(2, 4),
            0,
            4,
            reclaim_priority=2,
            workload_ids=("w1",),
            source_index=6,
        ),
    ]
    workloads = [
        Workload("w2", "A", Amount(1, 2), 1, 6, loan_ids=("l2",), source_index=7),
        Workload("w1", "A", Amount(2, 4), 0, 5, loan_ids=("l1",), source_index=8),
    ]
    first = Arbiter(spec).run(requests, loans, (), workloads)
    second = Arbiter(spec).run(
        list(reversed(requests)),
        list(reversed(loans)),
        (),
        list(reversed(workloads)),
    )
    assert stable_report(first.report) == stable_report(second.report)


def test_loader_is_order_independent(tmp_path: Path):
    ns = ROOT / "examples/namespaces.yaml"
    request_lines = (ROOT / "examples/requests.jsonl").read_text().splitlines()
    event_lines = (ROOT / "examples/events.jsonl").read_text().splitlines()
    workload_lines = (ROOT / "examples/workloads.jsonl").read_text().splitlines()

    a_req = tmp_path / "a-requests.jsonl"
    b_req = tmp_path / "b-requests.jsonl"
    a_ev = tmp_path / "a-events.jsonl"
    b_ev = tmp_path / "b-events.jsonl"
    a_wl = tmp_path / "a-workloads.jsonl"
    b_wl = tmp_path / "b-workloads.jsonl"
    a_req.write_text("\n".join(request_lines) + "\n")
    b_req.write_text("\n".join(reversed(request_lines)) + "\n")
    a_ev.write_text("\n".join(event_lines) + "\n")
    b_ev.write_text("\n".join(reversed(event_lines)) + "\n")
    a_wl.write_text("\n".join(workload_lines) + "\n")
    b_wl.write_text("\n".join(reversed(workload_lines)) + "\n")

    first = Arbiter(load_bundle(ns, a_req, a_ev, a_wl).platform).run(
        bundle=load_bundle(ns, a_req, a_ev, a_wl)
    )
    second = Arbiter(load_bundle(ns, b_req, b_ev, b_wl).platform).run(
        bundle=load_bundle(ns, b_req, b_ev, b_wl)
    )
    assert stable_report(first.report) == stable_report(second.report)


def test_capacity_and_reason_categories_are_account_consistent():
    # Platform capacity: both namespaces use their base, so even a tiny A
    # request is blocked at the shared pool first.
    spec = platform(
        [("A", (5, 10), (10, 20)), ("B", (5, 10), (10, 20))],
        capacity=(10, 20),
    )
    requests = [Request("p", "A", Amount(1, 2), 0, 1)]
    workloads = [
        Workload("wa", "A", Amount(5, 10), 0, 10),
        Workload("wb", "B", Amount(5, 10), 0, 10),
    ]
    result = Arbiter(spec).run(requests, (), (), workloads)
    row = result.requests[0]
    assert row["initial_reason_code"] == "platform_capacity_insufficient"
    assert row["initial_reason_category"] == "platform_capacity_insufficient"
    assert result.metrics["out_of_bounds_time_count"] == 0

    # A request larger than the namespace hard limit has one immediate answer.
    spec = platform([("A", (2, 4), (4, 8))])
    result = Arbiter(spec).run([Request("hard", "A", Amount(5, 1), 0, 1)])
    row = result.requests[0]
    assert row["status"] == "rejected"
    assert row["reason_code"] == "namespace_limit_exhausted"
    assert row["snapshot"]["namespace_limit"] == {"cpu": 4, "memory": 8}

    # Base quota exhaustion, with hard headroom still available.
    spec = platform([("A", (2, 4), (8, 16)), ("B", (2, 4), (8, 16))])
    result = Arbiter(spec).run(
        [Request("base", "A", Amount(1, 2), 1, 1)],
        (),
        (),
        [Workload("wa", "A", Amount(2, 4), 0, 5)],
    )
    row = result.requests[0]
    assert row["initial_reason_code"] == "base_quota_exhausted"
    assert row["initial_snapshot"]["active_borrow_in"] == {"cpu": 0, "memory": 0}

    # Borrowed headroom can itself be exhausted while the hard limit remains.
    spec = platform(
        [("A", (2, 4), (10, 20)), ("B", (8, 16), (10, 20))],
        capacity=(20, 40),
    )
    result = Arbiter(spec).run(
        [Request("borrow", "A", Amount(1, 2), 1, 1)],
        [Loan("l", "B", "A", Amount(2, 4), 0, 10, workload_ids=("wa",))],
        (),
        [Workload("wa", "A", Amount(4, 8), 0, 5, loan_ids=("l",))],
    )
    row = result.requests[0]
    assert row["initial_reason_code"] == "borrow_limit_exhausted"
    assert row["initial_snapshot"]["active_borrow_in"] == {"cpu": 2, "memory": 4}


def test_loan_protection_and_remaining_runtime_changes_reclaim_order():
    spec = platform(
        [("A", (2, 4), (10, 20)), ("B", (8, 16), (10, 20))],
        capacity=(10, 20),
    )
    loans = [
        Loan(
            "loan-short",
            "B",
            "A",
            Amount(1, 2),
            0,
            4,
            reclaim_priority=5,
            workload_ids=("work-short",),
        ),
        Loan(
            "loan-long",
            "B",
            "A",
            Amount(1, 2),
            0,
            4,
            reclaim_priority=1,
            workload_ids=("work-long",),
        ),
    ]
    base_work = Workload("base", "A", Amount(2, 2), 0, 20)

    def run(short_runtime, long_runtime):
        workloads = [
            deepcopy(base_work),
            Workload(
                "work-short",
                "A",
                Amount(1, 2),
                0,
                short_runtime,
                loan_ids=("loan-short",),
            ),
            Workload(
                "work-long",
                "A",
                Amount(1, 2),
                0,
                long_runtime,
                loan_ids=("loan-long",),
            ),
        ]
        return Arbiter(spec).run((), deepcopy(loans), (), workloads)

    first = run(5, 7)
    second = run(7, 5)
    assert first.metrics["reclaim_order"] == ["loan-short", "loan-long"]
    assert second.metrics["reclaim_order"] == ["loan-long", "loan-short"]
    for result in (first, second):
        assert result.metrics["unpaired_loan_entries"] == 0
        assert result.metrics["preempted_workloads"] == 0
        assert result.metrics["reclaimed_loans_with_running_users"] == 0
        assert result.metrics["expired_loan_reclaim_ratio"] >= 0.9
        for loan in result.loans:
            assert loan["status"] in {"reclaimed", "returned", "rejected", "noop"}
        for event in result.report["reclaim_events"]:
            assert event["loan_id"] in {"loan-short", "loan-long"}


def test_early_workload_end_and_late_return_close_exactly_once():
    spec = platform(
        [("A", (2, 4), (8, 16)), ("B", (8, 16), (12, 24))],
        capacity=(20, 40),
    )
    loan = Loan(
        "early",
        "B",
        "A",
        Amount(2, 4),
        0,
        6,
        workload_ids=("work",),
    )
    workload = Workload("work", "A", Amount(2, 4), 0, 10, loan_ids=("early",))
    end_event = {
        "kind": "workload_end",
        "workload_id": "work",
        "time": 2,
        "event_id": "end-work",
    }
    late_return = {
        "kind": "return",
        "loan_id": "early",
        "time": 4,
        "event_id": "late-return",
    }
    bundle = load_bundle(spec, None, [late_return, end_event])
    result = Arbiter(spec).run((), [loan], bundle.events, [workload])
    report_loan = result.loans[0]
    assert report_loan["status"] == "returned"
    assert report_loan["closed_at"] == 2
    assert report_loan["close_reason"] == "workload_ended"
    assert report_loan["paired"] is True
    assert result.metrics["unpaired_loan_entries"] == 0
    assert any("already closed" in warning for warning in result.report["warnings"])


def test_returned_quota_is_reusable_at_a_later_time():
    spec = platform(
        [("A", (2, 4), (4, 8)), ("B", (4, 8), (6, 12))],
        capacity=(6, 12),
    )
    loan = Loan(
        "temporary",
        "A",
        "B",
        Amount(2, 4),
        0,
        5,
    )
    return_event = {
        "kind": "return",
        "loan_id": "temporary",
        "time": 1,
        "event_id": "return-temporary",
    }
    bundle = load_bundle(spec, None, [return_event])
    result = Arbiter(spec).run(
        [Request("after-return", "A", Amount(2, 4), 2, 1)],
        [loan],
        bundle.events,
    )
    assert result.loans[0]["status"] == "returned"
    assert result.requests[0]["status"] == "admitted"
    assert result.metrics["out_of_bounds_time_count"] == 0


def test_boundary_cases_and_exact_remaining_quota():
    spec = platform([("A", (3, 6), (6, 12)), ("B", (3, 6), (6, 12))])
    loans = [
        Loan("missing", "B", None, Amount(1, 2), 0, 5),
        Loan("zero", "B", "A", Amount(0, 0), 0, 5),
        Loan("dup-a", "B", "A", Amount(1, 2), 5, 10),
        Loan("dup-a", "B", "A", Amount(1, 2), 5, 10),
    ]
    requests = [
        Request("a-exact", "A", Amount(3, 6), 0, 1),
        Request("b-after-exact", "A", Amount(1, 2), 0, 1),
        Request("duplicate", "B", Amount(1, 2), 0, 1),
        Request("duplicate", "B", Amount(1, 2), 0, 1),
    ]
    result = Arbiter(spec).run(requests, loans)
    by_id = {}
    for row in result.requests:
        by_id.setdefault(row["request_id"], []).append(row)
    assert by_id["a-exact"][0]["status"] == "admitted"
    assert by_id["b-after-exact"][0]["status"] == "admitted"
    assert by_id["b-after-exact"][0]["queue_wait"] == 1
    assert len(by_id["duplicate"]) == 2
    assert sum(row["status"] == "admitted" for row in by_id["duplicate"]) == 1
    assert sum(
        row["reason_code"] == "duplicate_request_id"
        for row in by_id["duplicate"]
    ) == 1

    loans_by_id = {}
    for row in result.loans:
        loans_by_id.setdefault(row["loan_id"], []).append(row)
    assert loans_by_id["missing"][0]["status"] == "rejected"
    assert loans_by_id["missing"][0]["decision_reason"] == "missing_borrower"
    assert loans_by_id["zero"][0]["status"] == "noop"
    assert loans_by_id["zero"][0]["decision_reason"] == "zero_borrow"
    assert sum(
        row["accepted"] for row in loans_by_id["dup-a"]
    ) == 1
    assert sum(
        row["decision_reason"] == "duplicate_loan_id"
        for row in loans_by_id["dup-a"]
    ) == 1


def test_peak_and_offpeak_acceptance_with_bounded_queue_wait():
    spec = platform(
        [("A", (10, 20), (20, 40)), ("B", (10, 20), (20, 40))],
        capacity=(20, 40),
    )
    requests = []
    for index in range(40):
        requests.append(
            {
                "request_id": f"peak-{index:03d}",
                "namespace": "A" if index % 2 == 0 else "B",
                "time": 0,
                "cpu": 1,
                "memory": 2,
                "duration": 1,
                "peak": True,
            }
        )
    for index in range(5):
        requests.append(
            {
                "request_id": f"low-{index:03d}",
                "namespace": "A",
                "time": 10 + index,
                "cpu": 1,
                "memory": 2,
                "duration": 1,
                "peak": False,
            }
        )
    result = arbitrate(spec, requests)
    metrics = result.metrics
    assert metrics["peak_admission_rate"] >= 0.85
    assert metrics["offpeak_admission_rate"] >= 0.9
    assert metrics["peak_max_queue_wait"] <= 30
    assert metrics["queue_wait_violation_count"] == 0
    assert metrics["out_of_bounds_time_count"] == 0
    assert all(
        row["queue_wait"] <= 30
        for row in result.requests
        if row["queue_wait"] is not None
    )


def test_cli_example_and_audit(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    output = tmp_path / "report.json"
    code = main(
        [
            "--namespaces",
            str(ROOT / "examples/namespaces.yaml"),
            "--requests",
            str(ROOT / "examples/requests.jsonl"),
            "--events",
            str(ROOT / "examples/events.jsonl"),
            "--workloads",
            str(ROOT / "examples/workloads.jsonl"),
            "--output",
            str(output),
            "--check",
        ]
    )
    assert code == 0
    report = json.loads(output.read_text())
    assert report["metrics"]["out_of_bounds_time_count"] == 0
    assert report["metrics"]["unpaired_loan_entries"] == 0
    assert report["metrics"]["preempted_workloads"] == 0
    audit = json.loads(capsys.readouterr().out)
    assert audit["ok"] is True
