from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from .common import load_json, write_json_atomic


LEDGER_SCHEMA_VERSION = 1


def empty_ledger() -> Dict[str, Any]:
    return {
        "schema_version": LEDGER_SCHEMA_VERSION,
        "created_logical_time": None,
        "updated_logical_time": None,
        "runs": [],
        "tombstones": {},
        "cleanup_records": [],
    }


def load_ledger(path: str) -> Dict[str, Any]:
    if not path or not os.path.exists(path):
        return empty_ledger()
    ledger = load_json(path)
    if not isinstance(ledger, dict) or "tombstones" not in ledger:
        raise ValueError(f"墓碑账目文件格式无效: {path}")
    ledger.setdefault("schema_version", LEDGER_SCHEMA_VERSION)
    ledger.setdefault("runs", [])
    ledger.setdefault("cleanup_records", [])
    ledger.setdefault("tombstones", {})
    return ledger


def save_ledger(path: str, ledger: Dict[str, Any]) -> None:
    write_json_atomic(path, ledger)


def record_run(
    ledger: Dict[str, Any],
    now: int,
    cleaned_tombstone_ids: List[str],
    reused_existing_ledger: bool,
) -> Dict[str, Any]:
    run = {
        "run_sequence": len(ledger.get("runs", [])) + 1,
        "logical_time": now,
        "reused_existing_ledger": reused_existing_ledger,
        "cleaned_tombstone_ids": list(cleaned_tombstone_ids),
    }
    ledger.setdefault("runs", []).append(run)
    ledger["updated_logical_time"] = now
    if ledger.get("created_logical_time") is None:
        ledger["created_logical_time"] = now
    return run


def upsert_observation(ledger: Dict[str, Any], tombstone: Dict[str, Any]) -> Dict[str, Any]:
    tombstone_id = str(tombstone["tombstone_id"])
    record = ledger["tombstones"].setdefault(tombstone_id, {
        "tombstone_id": tombstone_id,
        "config_id": tombstone["config_id"],
        "withdrawal_event_id": tombstone["withdrawal_event_id"],
        "withdrawn_at": tombstone["withdrawn_at"],
        "target_version": tombstone.get("target_version"),
        "observations": [],
        "cleanup_record": None,
    })
    observation = {
        "at_logical_time": int(tombstone["evaluation_logical_time"]),
        "status": tombstone["status"],
        "decision_code": tombstone.get("decision_code"),
        "live_ref_count": int(tombstone.get("live_ref_count", 0)),
        "window_elapsed": bool(tombstone.get("window_elapsed")),
        "alternative_ok": bool(tombstone.get("alternative_ok")),
        "reason_codes": tombstone.get("reason_codes", []),
        "live_refs": [
            {
                "terminal_id": ref["terminal_id"],
                "section_id": ref["section_id"],
                "read_version": ref["read_version"],
                "subscription_id": ref.get("subscription_id"),
                "expires_at": ref.get("subscription_expires_at"),
            }
            for ref in tombstone.get("live_refs", [])
        ],
        "residual_refs": [
            {
                "terminal_id": ref["terminal_id"],
                "section_id": ref["section_id"],
                "read_version": ref["read_version"],
                "subscription_status": ref.get("subscription_status"),
                "counted": ref.get("counted"),
                "alternative_version": (ref.get("alternative") or {}).get("version"),
                "alternative_event_id": (ref.get("alternative") or {}).get("event_id"),
            }
            for ref in tombstone.get("residual_references", [])
        ],
    }
    observations = record.setdefault("observations", [])
    replaced = False
    for index, existing in enumerate(observations):
        if int(existing.get("at_logical_time", -1)) == observation["at_logical_time"]:
            observations[index] = observation
            replaced = True
            break
    if not replaced:
        observations.append(observation)
    observations.sort(key=lambda item: int(item["at_logical_time"]))

    record.update({
        "config_id": tombstone["config_id"],
        "withdrawal_event_id": tombstone["withdrawal_event_id"],
        "withdrawn_at": tombstone["withdrawn_at"],
        "target_version": tombstone.get("target_version"),
        "latest_status": tombstone["status"],
        "latest_decision_code": tombstone.get("decision_code"),
        "latest_observation_at": observation["at_logical_time"],
        "latest_tombstone": tombstone,
    })
    return observation


def append_cleanup_record(ledger: Dict[str, Any], cleanup: Dict[str, Any]) -> bool:
    tombstone_id = str(cleanup["tombstone_id"])
    for existing in ledger.get("cleanup_records", []):
        if existing.get("tombstone_id") == tombstone_id:
            return False
    ledger.setdefault("cleanup_records", []).append(cleanup)
    record = ledger["tombstones"].setdefault(tombstone_id, {"tombstone_id": tombstone_id})
    record["cleanup_record"] = cleanup
    record["latest_status"] = "cleaned"
    record["cleaned_at_logical_time"] = cleanup["cleaned_at_logical_time"]
    return True


def query_ledger(
    ledger: Dict[str, Any],
    config_id: Optional[str] = None,
    terminal_id: Optional[str] = None,
    at_time: Optional[int] = None,
) -> Dict[str, Any]:
    matched: List[Dict[str, Any]] = []
    for tombstone_id, record in ledger.get("tombstones", {}).items():
        if config_id and str(record.get("config_id")) != config_id:
            continue
        if terminal_id:
            contains_terminal = False
            latest = record.get("latest_tombstone") or {}
            for ref in latest.get("references", []):
                if str(ref.get("terminal_id")) == terminal_id:
                    contains_terminal = True
            cleanup = record.get("cleanup_record") or {}
            for ref in cleanup.get("residual_references", []):
                if str(ref.get("terminal_id")) == terminal_id:
                    contains_terminal = True
            for observation in record.get("observations", []):
                for ref in observation.get("live_refs", []) + observation.get("residual_refs", []):
                    if str(ref.get("terminal_id")) == terminal_id:
                        contains_terminal = True
            if not contains_terminal:
                continue

        view: Dict[str, Any] = {
            "tombstone_id": tombstone_id,
            "config_id": record.get("config_id"),
            "withdrawal_event_id": record.get("withdrawal_event_id"),
            "withdrawn_at": record.get("withdrawn_at"),
            "latest_status": record.get("latest_status"),
            "cleanup_record": record.get("cleanup_record"),
            "observations": record.get("observations", []),
        }
        if at_time is not None:
            visible_observations = [
                item for item in record.get("observations", [])
                if int(item.get("at_logical_time", -1)) <= int(at_time)
            ]
            cleanup = record.get("cleanup_record")
            cleanup_visible = bool(
                cleanup and int(cleanup.get("cleaned_at_logical_time", 0)) <= int(at_time)
            )
            view["as_of_logical_time"] = int(at_time)
            view["visible_observations"] = visible_observations
            view["cleanup_visible"] = cleanup_visible
            if not cleanup_visible:
                view["cleanup_record"] = None
        matched.append(view)

    cleanup_history = ledger.get("cleanup_records", [])
    if at_time is not None:
        cleanup_history = [
            item for item in cleanup_history
            if int(item.get("cleaned_at_logical_time", 0)) <= int(at_time)
        ]
    if config_id:
        cleanup_history = [item for item in cleanup_history if item.get("config_id") == config_id]
    if terminal_id:
        cleanup_history = [
            item for item in cleanup_history
            if any(str(ref.get("terminal_id")) == terminal_id for ref in item.get("residual_references", []))
        ]

    return {
        "query": {
            "config_id": config_id,
            "terminal_id": terminal_id,
            "at_logical_time": at_time,
        },
        "tombstones": sorted(matched, key=lambda item: str(item.get("withdrawn_at"))),
        "cleanup_history": cleanup_history,
        "run_history": ledger.get("runs", []),
    }
