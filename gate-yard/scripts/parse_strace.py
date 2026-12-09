#!/usr/bin/env python3
import argparse
import json
import re
from collections import Counter

EVENT_RE = re.compile(
    r"^(?:(?P<pid>\d+)\s+)?"
    r"(?P<time>\d{2}:\d{2}:\d{2}\.\d+)\s+"
    r"(?P<body>.*?)\s*=\s*(?P<result>.*?)"
    r"(?:\s+<(?P<duration>[0-9]+(?:\.[0-9]+)?)>)?\s*$"
)
STACK_RE = re.compile(r"^\s*>\s+(?P<frame>.*)$")


def normalize_frame(frame):
    frame = frame.strip()
    frame = re.sub(r"\s+\[0x[0-9a-fA-F]+\]\s*$", "", frame)
    frame = re.sub(r"\+0x[0-9a-fA-F]+\)", ")", frame)
    frame = re.sub(r"\(\)\s*$", "()", frame)
    return frame


def app_frames(stack):
    frames = []
    for frame in stack:
        normalized = normalize_frame(frame)
        if "gate-yard/bin/gate-server" in normalized or any(
                name in normalized for name in (
                "process_one_request", "serve_connection", "worker_main",
                "apply_online_fix", "control_main", "main")):
            frames.append(normalized)
    return frames


def parse_log(path):
    events = []
    current = None
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\n")
            stack_match = STACK_RE.match(line)
            if stack_match and current is not None:
                current["stack"].append(stack_match.group("frame"))
                continue
            match = EVENT_RE.match(line)
            is_futex_event = bool(match) and (
                "futex(" in line or "futex resumed" in line
            )
            if not is_futex_event:
                continue
            if current is not None:
                events.append(current)
            duration_text = match.group("duration")
            current = {
                "time": match.group("time"),
                "pid": int(match.group("pid")) if match.group("pid") else None,
                "body": match.group("body"),
                "result": match.group("result"),
                "duration_seconds": float(duration_text) if duration_text else None,
                "stack": [],
                "complete": False,
            }
    if current is not None:
        events.append(current)
    for event in events:
        event["app_stack"] = app_frames(event["stack"])
        event["duration_ms"] = (event["duration_seconds"] * 1000.0
                                if event["duration_seconds"] is not None else None)
    return events


def signature(event):
    frames = event.get("app_stack") or []
    relevant = [frame for frame in frames if any(name in frame for name in (
        "pthread_mutex_lock", "sem_wait", "process_one_request",
        "serve_connection", "worker_main", "gate_business_run_schedule",
        "gate_business_run_query"))]
    if not relevant:
        relevant = frames[:8]
    return " -> ".join(relevant[:8]) if relevant else "<no-app-stack>"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True)
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--output-text", required=True)
    parser.add_argument("--long-threshold-ms", type=float, default=10.0)
    parser.add_argument("--top", type=int, default=40)
    args = parser.parse_args()

    events = parse_log(args.log)
    timed = [event for event in events if event["duration_ms"] is not None]
    long_events = [event for event in timed if event["duration_ms"] >= args.long_threshold_ms]
    very_long = [event for event in timed if event["duration_ms"] >= 100.0]
    signatures = Counter(signature(event) for event in long_events)
    all_signatures = Counter(signature(event) for event in timed if event["duration_ms"] is not None)

    top_events = sorted(long_events, key=lambda event: event["duration_ms"], reverse=True)[:args.top]
    summary = {
        "log": args.log,
        "futex_events": len(events),
        "timed_futex_events": len(timed),
        "long_events_ge_threshold_ms": args.long_threshold_ms,
        "long_event_count": len(long_events),
        "very_long_events_ge_100ms": len(very_long),
        "max_duration_ms": max((event["duration_ms"] for event in timed), default=None),
        "long_signature_counts": signatures.most_common(30),
        "all_wait_signature_counts": all_signatures.most_common(30),
        "top_events": [
            {
                "time": event["time"],
                "pid": event["pid"],
                "duration_ms": round(event["duration_ms"], 3),
                "body": event["body"][:500],
                "signature": signature(event),
                "stack": event["stack"][:24],
            }
            for event in top_events
        ],
    }
    with open(args.output_json, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)

    lines = [
        f"strace futex attribution: {args.log}",
        f"futex_events={len(events)} timed={len(timed)} "
        f"long>={args.long_threshold_ms}ms={len(long_events)} long>=100ms={len(very_long)} "
        f"max_ms={summary['max_duration_ms']}",
        "",
        "Repeated blocked call-path signatures:",
    ]
    for path, count in signatures.most_common(20):
        lines.append(f"[{count:4d}] {path}")
    lines.extend(["", f"Representative top {min(args.top, len(top_events))} waits:"])
    for index, event in enumerate(top_events[:20], 1):
        lines.append("")
        lines.append(f"#{index} time={event['time']} pid={event['pid']} "
                     f"duration_ms={event['duration_ms']:.3f}")
        lines.append(f"syscall: {event['body'][:300]}")
        lines.append("stack:")
        for frame in event["stack"][:18]:
            lines.append(f"  > {normalize_frame(frame)}")
    with open(args.output_text, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print(f"wrote {args.output_json} and {args.output_text}")
    print("\n".join(lines[:40]))


if __name__ == "__main__":
    main()
