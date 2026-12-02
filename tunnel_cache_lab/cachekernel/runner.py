"""End-to-end orchestration: live HTTP kernel, evidence and determinism."""

import copy
import hashlib
import json
import os

from . import client
from .audit import build_audit
from .clock import VirtualClock
from .evidence import (
    write_json,
    write_proxy_evidence,
    write_simulator_evidence,
)
from .http_servers import ProxyHTTPHandler, OriginHTTPHandler, build_server
from .origin_state import OriginState
from .proxy_core import ProxyEngine, sanitize_request_headers
from .simulator import run_simulation


def load_sequence(data_dir):
    with open(
        os.path.join(data_dir, "sequence.json"), "r", encoding="utf-8"
    ) as handle:
        return json.load(handle)


def run_live(sequence, data_dir, output_dir, origin_port, proxy_port,
             bind="127.0.0.1"):
    clock = VirtualClock(sequence["meta"]["base_epoch"])
    origin = OriginState(clock=clock, data_dir=data_dir, sequence=sequence)
    engine = ProxyEngine(
        origin=origin,
        clock=clock,
        capacity_bytes=sequence["meta"]["capacity_bytes"],
    )
    step_lookup = {step["step"]: step for step in sequence["steps"]}

    origin_server = build_server(
        bind,
        origin_port,
        OriginHTTPHandler,
        clock,
        origin=origin,
        step_lookup=step_lookup,
    )
    proxy_server = build_server(
        bind,
        proxy_port,
        ProxyHTTPHandler,
        clock,
        engine=engine,
        step_lookup=step_lookup,
    )

    client_results = []
    direct_results = []
    import threading

    origin_thread = threading.Thread(
        target=origin_server.serve_forever,
        kwargs={"poll_interval": 0.02},
        daemon=True,
    )
    proxy_thread = threading.Thread(
        target=proxy_server.serve_forever,
        kwargs={"poll_interval": 0.02},
        daemon=True,
    )
    origin_thread.start()
    proxy_thread.start()
    try:
        for step_info in sequence["steps"]:
            uri, method, headers, body = _step_request_with_data(
                sequence, step_info, data_dir
            )
            proxy_response = client.request(
                bind, proxy_port, method, uri, headers, body,
                step=step_info["step"],
            )
            client_results.append(
                _summarize(step_info, method, uri, proxy_response)
            )

            # Bypass-the-proxy control fetch on the same shared origin state.
            direct_response = client.request(
                bind, origin_port, method, uri,
                sanitize_request_headers(headers), body,
                step=step_info["step"],
            )
            direct_results.append(
                _summarize(step_info, method, uri, direct_response)
            )
    finally:
        proxy_server.shutdown()
        proxy_server.server_close()
        origin_server.shutdown()
        origin_server.server_close()

    # Map engine records to client cache-key digests for redacted diff alerts.
    for result, record in zip(client_results, engine.records):
        result["cache_key"] = record.get("cache_key")
        result["cache_key_digest"] = record.get("cache_key_digest")

    statistics = engine.statistics()
    write_proxy_evidence(
        output_dir,
        engine.records,
        statistics,
        engine.store.eviction_log,
        engine.store.snapshot(),
        origin.access_log,
    )
    return {
        "records": engine.records,
        "statistics": statistics,
        "evictions": engine.store.eviction_log,
        "snapshot": engine.store.snapshot(),
        "client_results": client_results,
        "direct_results": direct_results,
    }


def _step_request_with_data(sequence, step_info, data_dir):
    resource = sequence["resources"][step_info["resource"]]
    method = step_info["method"]
    headers = [
        (name, value) for name, value in step_info["request_headers"]
    ]
    body = b""
    if method == "PUT" and resource.get("upload_blob"):
        with open(
            os.path.join(data_dir, resource["upload_blob"]), "rb"
        ) as handle:
            body = handle.read()
    return resource["uri"], method, headers, body


def _summarize(step_info, method, uri, response):
    return {
        "step": step_info["step"],
        "method": method,
        "uri": uri,
        "status": response["status"],
        "headers_raw": response["headers"],
        "body": response["body"],
        "body_digest": response["body_digest"],
        "body_length": response["body_length"],
        "etag": response["etag"],
        "last_modified": response["last_modified"],
        "x_cache": response["x_cache"],
        "cache_key": None,
        "cache_key_digest": None,
    }


def file_fingerprint(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        digest.update(handle.read())
    return digest.hexdigest()


def deterministic_artifacts(output_dir):
    names = (
        "proxy_decisions.jsonl",
        "proxy_evidence.json",
        "simulator_decisions.jsonl",
        "simulator_evidence.json",
        "rule_audit.json",
        "eviction_report.json",
        "statistics.json",
    )
    return {
        name: file_fingerprint(os.path.join(output_dir, name))
        if os.path.exists(os.path.join(output_dir, name))
        else None
        for name in names
    }


def run_once(sequence, data_dir, output_dir, origin_port, proxy_port):
    os.makedirs(output_dir, exist_ok=True)
    proxy_run = run_live(
        sequence,
        data_dir,
        output_dir,
        origin_port=origin_port,
        proxy_port=proxy_port,
    )

    sim_clock = VirtualClock(sequence["meta"]["base_epoch"])
    simulator_run = run_simulation(
        copy.deepcopy(sequence), data_dir, sim_clock
    )
    write_simulator_evidence(output_dir, simulator_run)

    audit = build_audit(
        output_dir, proxy_run, simulator_run, sequence
    )
    write_json(
        os.path.join(output_dir, "eviction_report.json"),
        {
            "proxy_evictions": proxy_run["evictions"],
            "simulator_evictions": simulator_run["evictions"],
        },
    )
    write_json(
        os.path.join(output_dir, "statistics.json"),
        {
            "proxy": proxy_run["statistics"],
            "simulator": simulator_run["statistics"],
        },
    )
    return {
        "proxy": proxy_run,
        "simulator": simulator_run,
        "audit": audit,
        "fingerprints": deterministic_artifacts(output_dir),
    }


def run_full(data_dir, output_root, origin_port=8311, proxy_port=8312):
    sequence = load_sequence(data_dir)
    first_dir = os.path.join(output_root, "run1")
    second_dir = os.path.join(output_root, "run2")
    first = run_once(
        sequence, data_dir, first_dir, origin_port, proxy_port
    )
    second = run_once(
        sequence, data_dir, second_dir, origin_port, proxy_port
    )
    determinism = {
        "identical": first["fingerprints"] == second["fingerprints"],
        "run1": first["fingerprints"],
        "run2": second["fingerprints"],
    }
    write_json(
        os.path.join(output_root, "determinism_check.json"),
        determinism,
    )
    return first, second, determinism
