"""Generate a few hundred resources and compare local vs full advancement."""

import json
from pathlib import Path
import sys

from rescue_kernel import KernelEngine, _remove_tree


def _write_inputs(root, groups):
    resources_dir = root / "resources"
    resources_dir.mkdir(parents=True, exist_ok=True)
    sessions = []
    tasks = []
    messages = []
    events = []
    for index in range(groups):
        session_id = "session-%03d" % index
        task_id = "task-%03d" % index
        message_id = "message-%03d" % index
        sessions.append({
            "id": session_id,
            "type": "terminal_session",
            "finalizers": ["session-drain", "session-release"],
            "depends_on": [],
            "expected_cleanup_seq": 0,
        })
        task_dependencies = [session_id]
        if index:
            task_dependencies.append("task-%03d" % (index - 1))
        tasks.append({
            "id": task_id,
            "type": "transfer_task",
            "finalizers": ["task-flush", "task-ack"],
            "depends_on": task_dependencies,
            "expected_cleanup_seq": index + 1,
        })
        messages.append({
            "id": message_id,
            "type": "message",
            "finalizers": ["message-deliver", "message-audit"],
            "depends_on": [task_id],
            "expected_cleanup_seq": groups + index + 1,
        })
        events.extend([
            {"time": 1, "action": "delete", "object_id": message_id,
             "request_id": "delete-" + message_id},
            {"time": 1, "action": "delete", "object_id": task_id,
             "request_id": "delete-" + task_id},
            {"time": 1, "action": "delete", "object_id": session_id,
             "request_id": "delete-" + session_id},
        ])
    (resources_dir / "00-sessions.json").write_text(
        json.dumps(sessions), encoding="utf-8")
    (resources_dir / "01-tasks.json").write_text(
        json.dumps(tasks), encoding="utf-8")
    (resources_dir / "02-messages.json").write_text(
        json.dumps(messages), encoding="utf-8")
    events_path = root / "events.json"
    events_path.write_text(
        json.dumps({"events": events}), encoding="utf-8")
    return resources_dir, events_path


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    groups = 90
    if "--groups" in argv:
        position = argv.index("--groups")
        groups = int(argv[position + 1])
    root = Path(__file__).resolve().parent
    input_root = root / "benchmark_input"
    state_dir = root / "benchmark_state"
    _remove_tree(input_root)
    input_root.mkdir(parents=True)
    resources_dir, events_path = _write_inputs(input_root, groups)

    engine = KernelEngine(
        resources_dir=resources_dir,
        events_path=events_path,
        state_dir=state_dir,
        reset=True,
        scan_mode="incremental",
    )
    result = engine.run()
    if result["status"] != "COMPLETE":
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2
    comparison = engine.compare_with_full_reference()
    summary = {
        "objects": groups * 3,
        "callbacks": comparison["incremental"]["callback_total"],
        "incremental_callback_total":
            comparison["incremental"]["callback_total"],
        "full_reference_callback_total":
            comparison["full_reference"]["callback_total"],
        "callback_total_equal": comparison["callback_total_equal"],
        "per_object_callback_counts_equal":
            comparison["per_object_callback_counts_equal"],
        "states_equal": comparison["states_equal"],
        "removal_order_equal": comparison["removal_order_equal"],
        "completion_trace_equal": comparison["completion_trace_equal"],
        "all_equal": comparison["all_equal"],
        "incremental_full_graph_scans":
            result["report"]["advance_metrics"]["full_graph_scans"],
        "state_dir": str(state_dir),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if comparison["all_equal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

