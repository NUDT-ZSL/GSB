"""Offline cache-rule simulator reusing the exact proxy decision engine."""

from .headers import digest_body
from .origin_state import OriginState
from .proxy_core import ProxyEngine, sanitize_request_headers


def run_simulation(sequence, data_dir, clock):
    """Replay every step without sockets and return aligned evidence."""
    origin = OriginState(
        clock=clock,
        data_dir=data_dir,
        sequence=sequence,
    )
    engine = ProxyEngine(
        origin=origin,
        clock=clock,
        capacity_bytes=sequence["meta"]["capacity_bytes"],
    )

    direct_origin = OriginState(
        clock=clock,
        data_dir=data_dir,
        sequence=sequence,
    )
    direct_origin.versions = {key: 0 for key in direct_origin.versions}

    direct_responses = []
    for step_info in sequence["steps"]:
        method = step_info["method"]
        resource = sequence["resources"][step_info["resource"]]
        uri = resource["uri"]
        request_headers = [
            (name, value) for name, value in step_info["request_headers"]
        ]
        body_path = resource.get("upload_blob")
        request_body = b""
        if method == "PUT" and body_path:
            with open(
                "%s/%s" % (data_dir, body_path), "rb"
            ) as handle:
                request_body = handle.read()

        result = engine.handle(
            step_info, method, uri, request_headers, request_body
        )

        # Independent direct origin fetch, no conditional headers and no
        # shared state, representing "bypass the proxy" traffic.
        direct = direct_origin.handle(
            step_info,
            method,
            uri,
            sanitize_request_headers(request_headers),
            request_body,
        )
        direct_responses.append(
            {
                "step": step_info["step"],
                "status": direct["status"],
                "body_digest": digest_body(direct["body"]),
                "body_length": len(direct["body"]),
                "headers_raw": direct["headers"],
            }
        )

    return {
        "engine": engine,
        "origin": origin,
        "records": engine.records,
        "direct_responses": direct_responses,
        "statistics": engine.statistics(),
        "evictions": engine.store.eviction_log,
        "cache_snapshot": engine.store.snapshot(),
        "origin_access_log": origin.access_log,
    }
