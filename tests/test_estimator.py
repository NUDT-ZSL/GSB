from __future__ import annotations

from gsb.reporting import build_report
from gsb.service import NetworkService


def test_rejects_configured_outliers(service: NetworkService) -> None:
    rows = service.storage.get_estimates(include_rejected=True)
    rejected = {
        item["message_id"]: item["reject_reason"]
        for item in rows
        if item["status"] == "rejected"
    }
    assert rejected == {
        "MSG-T04-0034": "one_way_exceeds_twice_baseline",
        "MSG-T05-0119": "one_way_exceeds_twice_baseline",
        "MSG-T07-0072": "non_positive_rtt",
    }


def test_clock_jumps_are_linked_to_events(service: NetworkService) -> None:
    rows = service.storage.get_estimates(include_rejected=False)
    detections = [item for item in rows if item["jump_detected"]]
    assert len(detections) == 4
    assert {item["terminal_id"] for item in detections} == {"T01", "T03", "T05", "T07"}
    assert {item["jump_event_id"] for item in detections} == {
        "EVT-0001",
        "EVT-0003",
        "EVT-0005",
        "EVT-0006",
    }


def test_gap_inflation_and_segments(service: NetworkService) -> None:
    rows = service.storage.get_estimates(terminal_id="T03", include_rejected=False)
    assert any(item["gap_inflation_factor"] > 1.0 for item in rows)
    segments = service.segments("T01")
    assert segments["segment_count"] >= 2
    assert segments["segments"][-1]["jump_event_id"] == "EVT-0001"


def test_link_anomalies_and_report(service: NetworkService) -> None:
    anomalies = service.storage.get_anomalies()
    links = {item["link_id"] for item in anomalies}
    assert {"L-CORE1-PLATFORM", "WL-T02-AP3", "L-CORE2-PLATFORM", "L-AP4-SW2"}.issubset(
        links
    )
    clock_anomalies = [
        item for item in anomalies if item["cause"] == "clock_bias_unconverged"
    ]
    assert clock_anomalies
    assert clock_anomalies[0]["affected_terminals"] == ["T01"]
    report = build_report(service)
    assert report["uncertainty_coverage"]["bias"]["rate"] == 1.0
    assert report["uncertainty_coverage"]["one_way"]["rate"] == 1.0
    assert report["outlier_rejection"]["correctly_rejected_count"] == 3
    assert report["clock_jump_detection"]["missed_event_ids"] == []
    assert all(item["detected"] for item in report["truth_anomaly_comparison"])
    overlay = next(
        item
        for item in anomalies
        if item["link_id"] == "L-AP4-SW2" and item["cause"] == "link_degradation"
    )
    assert len(overlay["attribution_order"]) >= 2
    assert overlay["attribution_order"][0]["extra_us"] >= overlay["attribution_order"][1]["extra_us"]
