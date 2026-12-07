from __future__ import annotations

import json
from pathlib import Path

from isolation_replay.engine import run_experiment
from isolation_replay.store import EvidenceStore


ROOT = Path(__file__).resolve().parents[1]


def test_sqlite_evidence_chain_is_stable_across_reruns(tmp_path) -> None:
    database_path = tmp_path / "evidence.sqlite3"
    first = run_experiment(
        ROOT / "config" / "experiment.json",
        database_path=database_path,
        persist=True,
    )
    store = EvidenceStore(database_path)
    request_id = next(
        request.request_id
        for request in first.requests
        if request.labels.get("scenario") == "both_violation"
    )
    first_chain = store.get_request_evidence(request_id)
    first_report = store.get_run_report(first.run_id)

    assert first_chain["decision"]["admitted"] is False
    assert first_chain["violation"]["violation_types"] == [
        "subscription",
        "write",
    ]
    assert first_chain["delivery"]["status"] == "not_delivered"

    second = run_experiment(
        ROOT / "config" / "experiment.json",
        database_path=database_path,
        persist=True,
    )
    second_chain = store.get_request_evidence(request_id)
    second_report = store.get_run_report(second.run_id)

    assert first.run_id == second.run_id
    assert first_chain == second_chain
    assert first_report == second_report
    assert json.dumps(first_chain, sort_keys=True, ensure_ascii=False) == json.dumps(
        second_chain, sort_keys=True, ensure_ascii=False
    )


def test_team_query_returns_report_and_inbound_outbound_chains(tmp_path) -> None:
    database_path = tmp_path / "team_evidence.sqlite3"
    result = run_experiment(
        ROOT / "config" / "experiment.json",
        database_path=database_path,
        persist=True,
    )
    store = EvidenceStore(database_path)
    team_evidence = store.get_team_evidence("RAMP_B")
    assert team_evidence is not None
    assert team_evidence["team_report"]["team"] == "RAMP_B"
    assert team_evidence["evidence_chains"]
    assert len(team_evidence["evidence_chains"]) == len(
        [
            request
            for request in result.requests
            if request.source_team == "RAMP_B" or request.target_team == "RAMP_B"
        ]
    )
    assert team_evidence["run_id"] == result.run_id


def test_load_error_request_id_returns_error_evidence_chain(tmp_path) -> None:
    database_path = tmp_path / "load_error_evidence.sqlite3"
    result = run_experiment(
        ROOT / "config" / "experiment.json",
        database_path=database_path,
        persist=True,
    )
    store = EvidenceStore(database_path)
    load_error = next(
        error for error in result.load_errors if error.reason == "班组未知"
    )
    chain = store.get_request_evidence(load_error.request_id)
    assert chain is not None
    assert chain["request"] is None
    assert chain["decision"] is None
    assert chain["delivery"] is None
    assert chain["load_errors"][0]["field"] == "source_team"
    assert chain["load_errors"][0]["reason"] == "班组未知"
