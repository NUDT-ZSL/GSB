from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def _request(
    method: str,
    url: str,
    body: dict[str, object] | None = None,
) -> tuple[int, dict[str, object]]:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.load(response)
            return response.status, payload
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            payload = {"error": {"code": "http_error", "message": raw.decode("utf-8", "replace")}}
        return error.code, payload


def _print(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _load_request(path: str | None) -> dict[str, object]:
    if path is None:
        return {}
    with Path(path).open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise SystemExit("request JSON must be an object")
    return value


def _base_url(value: str) -> str:
    return value.rstrip("/")


def command_submit(args: argparse.Namespace) -> int:
    status, payload = _request(
        "POST",
        f"{_base_url(args.base_url)}/api/jobs",
        _load_request(args.request),
    )
    _print(payload)
    return 0 if status in {200, 202} else 1


def command_status(args: argparse.Namespace) -> int:
    status, payload = _request(
        "GET", f"{_base_url(args.base_url)}/api/jobs/{args.job_id}"
    )
    _print(payload)
    return 0 if status == 200 else 1


def command_result(args: argparse.Namespace) -> int:
    status, payload = _request(
        "GET", f"{_base_url(args.base_url)}/api/jobs/{args.job_id}/result"
    )
    if status != 200:
        _print(payload)
        return 1
    if args.output:
        with Path(args.output).open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        print(f"wrote {args.output}")
    else:
        _print(payload)
    return 0


def command_cancel(args: argparse.Namespace) -> int:
    status, payload = _request(
        "DELETE", f"{_base_url(args.base_url)}/api/jobs/{args.job_id}"
    )
    _print(payload)
    return 0 if status in {200, 202} else 1


def command_run(args: argparse.Namespace) -> int:
    status, submitted = _request(
        "POST",
        f"{_base_url(args.base_url)}/api/jobs",
        _load_request(args.request),
    )
    if status not in {200, 202}:
        _print(submitted)
        return 1
    job_id = submitted["job_id"]
    print(f"submitted {job_id}", file=sys.stderr)
    deadline = time.monotonic() + args.timeout
    while True:
        status, summary = _request(
            "GET", f"{_base_url(args.base_url)}/api/jobs/{job_id}"
        )
        if status != 200:
            _print(summary)
            return 1
        phase = summary.get("progress", {}).get("phase")
        print(f"status={summary.get('status')} phase={phase}", file=sys.stderr)
        if summary.get("status") in {"completed", "cancelled", "failed"}:
            break
        if time.monotonic() >= deadline:
            print("timed out waiting for the job", file=sys.stderr)
            return 1
        time.sleep(args.poll_interval)
    status, result = _request(
        "GET", f"{_base_url(args.base_url)}/api/jobs/{job_id}/result"
    )
    if status != 200:
        _print(result)
        return 1
    if args.output:
        with Path(args.output).open("w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        print(f"wrote {args.output}")
    else:
        _print(result)
    return 0 if summary.get("status") != "failed" else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Local HTTP client for the gradient accounting service"
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:5000")
    subparsers = parser.add_subparsers(dest="command", required=True)

    submit = subparsers.add_parser("submit")
    submit.add_argument("--request", help="JSON request file; defaults to an empty object")
    submit.set_defaults(function=command_submit)

    status = subparsers.add_parser("status")
    status.add_argument("job_id")
    status.set_defaults(function=command_status)

    result = subparsers.add_parser("result")
    result.add_argument("job_id")
    result.add_argument("--output")
    result.set_defaults(function=command_result)

    cancel = subparsers.add_parser("cancel")
    cancel.add_argument("job_id")
    cancel.set_defaults(function=command_cancel)

    run = subparsers.add_parser("run")
    run.add_argument("--request", help="JSON request file; defaults to an empty object")
    run.add_argument("--output", default="report.json")
    run.add_argument("--timeout", type=float, default=120.0)
    run.add_argument("--poll-interval", type=float, default=0.2)
    run.set_defaults(function=command_run)

    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    raise SystemExit(arguments.function(arguments))
