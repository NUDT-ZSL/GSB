"""验收核心：真实多线程并发下的 CAS 裁决与重试竞争。"""

from __future__ import annotations

import threading

import requests

from rvs.seed import build_config

O1 = "TURBINE-HL-01"


def _post(base_url, version, terminal, value):
    return requests.post(
        f"{base_url}/api/objects/{O1}/updates",
        json={
            "resourceVersion": version,
            "terminalId": terminal,
            "config": build_config(O1, value),
        },
        timeout=15,
    )


def test_concurrent_same_version_updates_exactly_one_wins(live_factory):
    base_url, _ = live_factory("concurrent-cas")
    thread_count = 12
    barrier = threading.Barrier(thread_count)
    outcomes: list[dict] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        value = round(4.2 + index * 0.13, 2)
        barrier.wait()
        response = _post(base_url, 1, f"terminal-conc-{index}", value)
        body = response.json()
        with lock:
            outcomes.append(
                {
                    "index": index,
                    "value": value,
                    "status": response.status_code,
                    "version": body.get("resourceVersion"),
                    "currentVersion": body.get("currentVersion"),
                    "auditId": body.get("auditId"),
                }
            )

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(thread_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(outcomes) == thread_count
    winners = [item for item in outcomes if item["status"] == 200]
    losers = [item for item in outcomes if item["status"] == 409]
    assert len(winners) == 1, outcomes
    assert len(losers) == thread_count - 1
    winner = winners[0]
    assert winner["version"] == 2
    assert all(item["currentVersion"] == 2 and item["auditId"] for item in losers)

    final = requests.get(f"{base_url}/api/objects/{O1}", timeout=10).json()
    assert final["resourceVersion"] == 2
    assert final["monitoringParameters"]["vibrationThreshold"]["value"] == winner["value"]

    # 所有 409 都有独立审计号，且审计条数 == 冲突数
    audits = requests.get(f"{base_url}/api/objects/{O1}/audits", timeout=10).json()
    assert audits["count"] == thread_count - 1
    assert len({a["auditId"] for a in audits["audits"]}) == thread_count - 1


def test_concurrent_retry_storm_single_winner_per_round(live_factory):
    base_url, _ = live_factory("concurrent-retry")
    # 先制造一次 v1 -> v2 的成功写入
    first = _post(base_url, 1, "terminal-leader", 4.77)
    assert first.status_code == 200

    thread_count = 10
    barrier = threading.Barrier(thread_count)
    outcomes: list[dict] = []
    lock = threading.Lock()

    def retry_worker(index: int) -> None:
        value = round(5.0 + index * 0.11, 2)
        latest = requests.get(f"{base_url}/api/objects/{O1}", timeout=10).json()
        current_version = latest["resourceVersion"]  # 所有终端都拉到 v2
        barrier.wait()
        response = _post(base_url, current_version, f"terminal-retry-{index}", value)
        body = response.json()
        with lock:
            outcomes.append(
                {
                    "index": index,
                    "value": value,
                    "status": response.status_code,
                    "newVersion": body.get("resourceVersion"),
                    "currentVersion": body.get("currentVersion"),
                }
            )

    threads = [threading.Thread(target=retry_worker, args=(i,)) for i in range(thread_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    winners = [item for item in outcomes if item["status"] == 200]
    losers = [item for item in outcomes if item["status"] == 409]
    assert len(winners) == 1, outcomes
    assert len(losers) == thread_count - 1
    assert winners[0]["newVersion"] == 3
    assert all(item["currentVersion"] == 3 for item in losers)

    final = requests.get(f"{base_url}/api/objects/{O1}", timeout=10).json()
    assert final["resourceVersion"] == 3
    assert final["monitoringParameters"]["vibrationThreshold"]["value"] == winners[0]["value"]


def test_mixed_terminal_interleaving_matches_serialized_cas(live_factory):
    """多终端各自携带不同版本交错提交，最终版本=1+成功数，内容=最后成功者。"""
    base_url, _ = live_factory("mixed-interleave")
    actions = [
        ("terminal-A", 1, 4.10),  # accept ->2
        ("terminal-B", 1, 4.20),  # conflict cur2
        ("terminal-C", 2, 4.30),  # accept ->3
        ("terminal-A", 2, 4.40),  # conflict cur3
        ("terminal-B", 3, 4.50),  # accept ->4
        ("terminal-D", 1, 4.60),  # conflict cur4
        ("terminal-C", 4, 4.70),  # accept ->5  (last success)
        ("terminal-A", 4, 4.80),  # A 仍持 v4，当前已是 v5 -> conflict
    ]
    success_values = []
    for terminal, version, value in actions:
        response = _post(base_url, version, terminal, value)
        assert response.status_code in (200, 409)
        if response.status_code == 200:
            success_values.append(value)

    final = requests.get(f"{base_url}/api/objects/{O1}", timeout=10).json()
    assert final["resourceVersion"] == 1 + len(success_values) == 5
    assert final["monitoringParameters"]["vibrationThreshold"]["value"] == success_values[-1]

    diag = requests.get(f"{base_url}/api/diagnostics/{O1}", timeout=10).json()["objects"][0]
    assert diag["contentMatchesLastSuccess"] is True
    assert len(diag["conflictAudits"]) == 4
