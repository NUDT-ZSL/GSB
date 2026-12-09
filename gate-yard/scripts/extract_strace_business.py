#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_strace import parse_log, normalize_frame


def time_seconds(value):
    hour, minute, second = value.split(":")
    return int(hour) * 3600 + int(minute) * 60 + float(second)


def simple_frame(frame):
    frame = normalize_frame(frame)
    frame = re.sub(r"^.*/([^/]+)\(", r"\1(", frame)
    frame = re.sub(r"\+0x?[0-9a-fA-F]+\)", ")", frame)
    return frame


def business_events(events):
    result = []
    for event in events:
        stack_text = "\n".join(event.get("stack", []))
        if "pthread_mutex_lock" not in stack_text:
            continue
        if "serve_connection" not in stack_text and "process_one_request" not in stack_text:
            continue
        frames = [simple_frame(frame) for frame in event.get("stack", [])]
        chain = []
        for index, frame in enumerate(frames):
            if "pthread_mutex_lock" in frame:
                chain = frames[index:min(len(frames), index + 4)]
                break
        event["chain"] = " -> ".join(chain) if chain else "<unknown>"
        result.append(event)
    return result


def group_summary(events):
    durations = sorted(e["duration_ms"] for e in events if e["duration_ms"] is not None)
    counts = {
        "events": len(events),
        "ge_20ms": sum(d >= 20 for d in durations),
        "ge_100ms": sum(d >= 100 for d in durations),
        "ge_500ms": sum(d >= 500 for d in durations),
        "ge_1000ms": sum(d >= 1000 for d in durations),
        "max_ms": round(max(durations), 3) if durations else None,
        "p99_ms": round(durations[min(len(durations) - 1, int(0.99 * (len(durations) - 1)))], 3)
        if durations else None,
    }
    signatures = Counter(e["chain"] for e in events)
    return counts, signatures.most_common(12)


def render_group(title, events, limit=25):
    counts, signatures = group_summary(events)
    lines = [title, json.dumps(counts, ensure_ascii=False, indent=2), "", "Call chains:"]
    for chain, count in signatures:
        lines.append(f"[{count:5d}] {chain}")
    lines.extend(["", f"Representative longest events (up to {limit}):"])
    for event in sorted(events, key=lambda e: e["duration_ms"] or -1, reverse=True)[:limit]:
        lines.append("")
        lines.append(f"time={event['time']} pid={event['pid']} duration_ms={event['duration_ms']:.3f}")
        lines.append(f"chain={event['chain']}")
        for frame in event.get("stack", [])[:16]:
            lines.append(f"  > {simple_frame(frame)}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True)
    parser.add_argument("--repair-time", help="HH:MM:SS[.f] wall time from server log")
    parser.add_argument("--server-log", help="Server structured log containing online_repair_applied")
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--output-text", required=True)
    args = parser.parse_args()

    repair_time = args.repair_time
    if repair_time is None and args.server_log and os.path.exists(args.server_log):
        pattern = re.compile(r"T(\d{2}:\d{2}:\d{2})\+\d{4}\.(\d{3})")
        with open(args.server_log, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if "event=online_repair_applied" in line:
                    match = pattern.search(line)
                    if match:
                        repair_time = f"{match.group(1)}.{match.group(2)}"
                        break
    if repair_time is None:
        raise SystemExit("Provide --repair-time or a server log with online_repair_applied")

    events = business_events(parse_log(args.log))
    repair = time_seconds(repair_time)
    before = [e for e in events if time_seconds(e["time"]) < repair]
    after = [e for e in events if time_seconds(e["time"]) >= repair]
    before_counts, before_chains = group_summary(before)
    after_counts, after_chains = group_summary(after)
    payload = {
        "log": args.log,
        "repair_wall_time": repair_time,
        "before_repair": {"counts": before_counts, "chains": before_chains},
        "after_repair": {"counts": after_counts, "chains": after_chains},
        "representative_before": [
            {"time": e["time"], "pid": e["pid"], "duration_ms": round(e["duration_ms"], 3),
             "chain": e["chain"], "stack": [simple_frame(f) for f in e["stack"][:18]]}
            for e in sorted(before, key=lambda e: e["duration_ms"] or -1, reverse=True)[:30]
        ],
        "representative_after": [
            {"time": e["time"], "pid": e["pid"], "duration_ms": round(e["duration_ms"], 3),
             "chain": e["chain"], "stack": [simple_frame(f) for f in e["stack"][:18]]}
            for e in sorted(after, key=lambda e: e["duration_ms"] or -1, reverse=True)[:20]
        ],
    }
    with open(args.output_json, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    text = "\n\n".join([
        "Strace business-lock attribution extracted from -f -k futex trace",
        f"repair wall time: {repair_time}",
        render_group("BEFORE ONLINE REPAIR", before),
        render_group("AFTER ONLINE REPAIR", after, limit=15),
    ]) + "\n"
    with open(args.output_text, "w", encoding="utf-8") as handle:
        handle.write(text)
    print(json.dumps({"before": before_counts, "after": after_counts}, ensure_ascii=False, indent=2))
    print(f"wrote {args.output_json} and {args.output_text}")


if __name__ == "__main__":
    main()
