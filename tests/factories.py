"""测试用最小工程构造器，便于手工构造滞留/回滚等确定场景。"""

from __future__ import annotations


def make_project() -> dict:
    return {
        "project_id": "proj-test",
        "domain": "gateway.test",
        "meta": {
            "snapshot_time": 100,
            "cutover_time": 200,
            "request_start": 120,
            "time_unit": "logical_tick",
        },
        "resolution_events": [
            {"event_id": "evt-old", "time": 0, "domain": "gateway.test", "version": "old",
             "ttl": 120, "backend_ids": ["ob-1"]},
            {"event_id": "evt-new", "time": 200, "domain": "gateway.test", "version": "new",
             "ttl": 300, "backend_ids": ["nb-1"]},
        ],
        "backends": [
            {"backend_id": "ob-1", "version": "old", "ip": "10.0.0.1", "protocol": "TCP", "weight": 100},
            {"backend_id": "nb-1", "version": "new", "ip": "10.0.1.1", "protocol": "QUIC", "weight": 100},
        ],
        "terminals": [],
        "requests": [],
        "drain": {
            "start_time": 200,
            "step_seconds": 20,
            "timeout_seconds": 60,
            "max_idle_hold": 40,
            "weight_schedule": [
                {"step": 0, "weights": {"ob-1": 100}},
                {"step": 1, "weights": {"ob-1": 50}},
                {"step": 2, "weights": {"ob-1": 10}},
                {"step": 3, "weights": {"ob-1": 0}},
            ],
            "rollback_thresholds": {"stranded_ratio": 0.2, "max_unfinished": 10},
        },
        "generator": {"tool": "test", "seed": 1, "params": {}},
    }


def add_terminal(project, tid, cache_status="fresh", last_resolve=80, ttl=120,
                 cached_version="old", pool=None, effective_time=None):
    project["terminals"].append(
        {
            "terminal_id": tid,
            "cache_status": cache_status,
            "last_resolve_time": last_resolve,
            "effective_time": effective_time if effective_time is not None else last_resolve,
            "cached_ttl": ttl,
            "cached_version": cached_version,
            "pool": pool or [],
        }
    )


def add_request(project, rid, tid, arrival, protocol="TCP", duration=10):
    project["requests"].append(
        {
            "request_id": rid,
            "terminal_id": tid,
            "arrival_time": arrival,
            "protocol": protocol,
            "duration": duration,
        }
    )


def old_connection(cid, tid, active=0, last_used=90, idle_timeout=100, max_concurrency=2):
    return {
        "connection_id": cid,
        "backend_id": "ob-1",
        "remote_ip": "10.0.0.1",
        "protocol": "TCP",
        "active_requests": active,
        "state": "active" if active else "idle",
        "idle_timeout": idle_timeout,
        "max_concurrency": max_concurrency,
        "last_used_time": last_used,
    }
