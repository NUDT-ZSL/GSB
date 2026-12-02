"""Kubernetes-style finalizer kernel for a local mountain-rescue registry.

The implementation intentionally uses only Python's standard library.  The
canonical state is one atomically replaced JSON document so a simulated
failure between finalizer callbacks always leaves a restartable snapshot.
"""

from dataclasses import dataclass, field
import heapq
import json
from pathlib import Path


STATE_NORMAL = "NORMAL"
STATE_PENDING = "PENDING_DELETION"
STATE_BLOCKED = "BLOCKED"
STATE_REMOVED = "REMOVED"

VALID_STATES = {
    STATE_NORMAL,
    STATE_PENDING,
    STATE_BLOCKED,
    STATE_REMOVED,
}

RESULT_SUCCESS = "SUCCESS"
RESULT_BLOCKED = "BLOCKED"
RESULT_REMOVED = "REMOVED"
RESULT_ACCEPTED = "ACCEPTED"
RESULT_VERSION_CONFLICT = "VERSION_CONFLICT"
RESULT_SKIPPED = "SKIPPED"

E_DEP_UNKNOWN = "E_DEP_UNKNOWN"
E_DUP_ID = "E_DUP_ID"
E_DEP_CYCLE = "E_DEP_CYCLE"
E_DEL_CONFLICT = "E_DEL_CONFLICT"
E_EVENT_INVALID = "E_EVENT_INVALID"
E_MANIFEST_INVALID = "E_MANIFEST_INVALID"
E_STATE_CORRUPT = "E_STATE_CORRUPT"

DELETE_ACTIONS = {
    "delete",
    "delete_request",
    "request_delete",
    "remove_request",
    "delete_object",
}
ADD_ACTIONS = {
    "add_dependency",
    "add_reference",
    "reference_added",
    "depend",
}
REVOKE_ACTIONS = {
    "revoke_reference",
    "revoke_dependency",
    "remove_reference",
    "remove_dependency",
    "reference_revoked",
    "unref",
} 
UPDATE_ACTIONS = {
    "update",
    "update_request",
    "version_update",
    "concurrent_update",
}


class InjectedFailure(Exception):
    """Raised at a configured point between two finalizer callbacks."""

    def __init__(self, object_id, finalizer, reason):
        super().__init__(reason)
        self.object_id = object_id
        self.finalizer = finalizer
        self.reason = reason


class CallbackFailure(Exception):
    """Raised when a user supplied cleanup callback fails."""

    def __init__(self, object_id, finalizer, cause):
        super().__init__("cleanup callback failed for %s/%s: %s" %
                         (object_id, finalizer, cause))
        self.object_id = object_id
        self.finalizer = finalizer
        self.cause = cause


@dataclass
class Resource:
    object_id: str
    kind: str
    finalizers: list = field(default_factory=list)
    finalizer_seq: dict = field(default_factory=dict)
    dependencies: list = field(default_factory=list)
    expected_cleanup_seq: int = 0
    cleanup_seq_explicit: bool = False
    manifest_file: str = ""
    manifest_index: int = 0
    manifest_order: int = 0
    version: int = 0
    state: str = STATE_NORMAL
    deleted_at: object = None
    completed_finalizers: list = field(default_factory=list)
    blocking_reason: object = None
    blocking_dependencies: list = field(default_factory=list)
    dependency_chains: list = field(default_factory=list)
    deletion_requests: list = field(default_factory=list)
    removed_at: object = None
    removal_index: object = None

    def next_finalizer(self):
        if self.finalizers:
            return self.finalizers[0]
        return None

    def to_dict(self):
        return {
            "object_id": self.object_id,
            "id": self.object_id,
            "type": self.kind,
            "kind": self.kind,
            "finalizers": list(self.finalizers),
            "finalizer_seq": dict(self.finalizer_seq),
            "dependencies": list(self.dependencies),
            "depends_on": list(self.dependencies),
            "expected_cleanup_seq": self.expected_cleanup_seq,
            "cleanup_seq_explicit": self.cleanup_seq_explicit,
            "manifest_file": self.manifest_file,
            "manifest_index": self.manifest_index,
            "manifest_order": self.manifest_order,
            "version": self.version,
            "state": self.state,
            "deleted_at": self.deleted_at,
            "completed_finalizers": list(self.completed_finalizers),
            "blocking_reason": self.blocking_reason,
            "blocking_dependencies": list(self.blocking_dependencies),
            "dependency_chains": [list(chain)
                                  for chain in self.dependency_chains],
            "deletion_requests": list(self.deletion_requests),
            "removed_at": self.removed_at,
            "removal_index": self.removal_index,
        }

    @classmethod
    def from_dict(cls, payload):
        object_id = payload.get("object_id", payload.get("id", ""))
        kind = payload.get("type", payload.get("kind", ""))
        resource = cls(
            object_id=str(object_id),
            kind=str(kind),
            finalizers=[str(item) for item in payload.get("finalizers", [])],
            finalizer_seq=dict(payload.get("finalizer_seq", {})),
            dependencies=[str(item) for item in payload.get(
                "dependencies", payload.get("depends_on", []))],
            expected_cleanup_seq=int(payload.get("expected_cleanup_seq", 0)),
            cleanup_seq_explicit=bool(payload.get(
                "cleanup_seq_explicit", False)),
            manifest_file=str(payload.get("manifest_file", "")),
            manifest_index=int(payload.get("manifest_index", 0)),
            manifest_order=int(payload.get("manifest_order", 0)),
            version=int(payload.get("version", 0)),
            state=str(payload.get("state", STATE_NORMAL)),
            deleted_at=payload.get("deleted_at"),
            completed_finalizers=[str(item) for item in payload.get(
                "completed_finalizers", [])],
            blocking_reason=payload.get("blocking_reason"),
            blocking_dependencies=[str(item) for item in payload.get(
                "blocking_dependencies", [])],
            dependency_chains=[
                [str(item) for item in chain]
                for chain in payload.get("dependency_chains", [])
            ],
            deletion_requests=list(payload.get("deletion_requests", [])),
            removed_at=payload.get("removed_at"),
            removal_index=payload.get("removal_index"),
        )
        if resource.state not in VALID_STATES:
            resource.state = STATE_NORMAL
        return resource


def _atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _atomic_json(path, payload):
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    _atomic_text(path, text + "\n")


def _write_jsonl(path, records):
    lines = [
        json.dumps(record, ensure_ascii=False, sort_keys=True)
        for record in records
    ]
    _atomic_text(path, "".join(line + "\n" for line in lines))


def _remove_tree(path):
    path = Path(path)
    if not path.exists():
        return
    for child in sorted(path.rglob("*"), key=lambda item: len(item.parts),
                        reverse=True):
        if child.is_file() or child.is_symlink():
            child.unlink()
        elif child.is_dir():
            child.rmdir()
    if path.is_dir():
        path.rmdir()


def _canonical_event(event):
    return json.dumps(event, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _logical_key(value):
    if isinstance(value, bool):
        return (0, float(value))
    if isinstance(value, (int, float)):
        return (0, float(value))
    text = str(value)
    try:
        return (0, float(text))
    except ValueError:
        return (1, text)


def _normalize_kind(value):
    text = str(value or "").strip().lower().replace("-", "_")
    text = text.replace(" ", "_")
    aliases = {
        "message": "message",
        "messages": "message",
        "msg": "message",
        "transfer": "transfer_task",
        "transfer_task": "transfer_task",
        "transfer_tasks": "transfer_task",
        "transfertask": "transfer_task",
        "task": "transfer_task",
        "terminal_session": "terminal_session",
        "terminal_sessions": "terminal_session",
        "terminalsession": "terminal_session",
        "session": "terminal_session",
        "sessions": "terminal_session",
    }
    return aliases.get(text, text)


def _first_present(payload, names, default=None):
    for name in names:
        if name in payload and payload[name] is not None:
            return payload[name]
    return default


def _section(payload, name):
    value = payload.get(name)
    return value if isinstance(value, dict) else {}


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _extract_reference(value):
    if isinstance(value, dict):
        reference = _first_present(
            value, ["object_id", "id", "target", "target_id", "reference",
                    "ref", "upstream", "depends_on"])
        if reference is not None:
            return str(reference)
        return None
    if value is None:
        return None
    text = str(value)
    return text if text else None


def _extract_finalizer(value):
    if isinstance(value, dict):
        name = _first_present(
            value, ["name", "finalizer", "id", "key", "handler"])
        if name is None:
            return None, 0
        sequence = _first_present(
            value, ["cleanup_seq", "expected_cleanup_seq", "order", "seq"],
            default=0)
        try:
            sequence = int(sequence)
        except (TypeError, ValueError):
            sequence = 0
        return str(name), sequence
    if value is None:
        return None, 0
    text = str(value)
    return (text, 0) if text else (None, 0)


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class KernelEngine:
    """Deterministic local deletion kernel.

    scan_mode="incremental" is the production path.  "full" is used only by
    the benchmark/reference command to prove that local wake-up does not miss
    a reverse dependency.
    """

    def __init__(self, resources_dir, events_path, state_dir, reset=False,
                 scan_mode="incremental", callback=None,
                 fail_after_callbacks=None, fail_before_finalizer=None,
                 write_outputs=True, checkpoint=True):
        self.resources_dir = Path(resources_dir)
        self.events_path = Path(events_path)
        self.state_dir = Path(state_dir)
        self.reset = bool(reset)
        self.scan_mode = scan_mode
        self.callback = callback
        self.fail_after_callbacks = fail_after_callbacks
        self.fail_before_finalizer = fail_before_finalizer
        self.write_outputs = bool(write_outputs)
        self.checkpoint = bool(checkpoint)

        self.resources = {}
        self.tombstones = {}
        self.dependents_index = {}
        self.logs = []
        self.removal_order = []
        self.manifest_errors = []
        self.runtime_errors = []
        self.conflicts = []
        self.events = []
        self.manifest_signature = ""
        self.current_time = None
        self.status = "NEW"
        self.failure = None
        self.benchmark = None
        self.session_callbacks = 0
        self._fail_before_parts = None
        if fail_before_finalizer:
            if ":" in str(fail_before_finalizer):
                object_id, finalizer = str(fail_before_finalizer).split(":", 1)
                self._fail_before_parts = (object_id, finalizer)
            else:
                self._fail_before_parts = ("", str(fail_before_finalizer))

        self.progress = {
            "schema": "rescue-kernel-progress/v1",
            "manifest_signature": "",
            "status": "NEW",
            "event_seq": 0,
            "callback_counts": {},
            "finalizer_runs": {},
            "completion_trace": [],
            "delete_requests": {},
            "processed_events": {},
            "conflicts_seen": {},
            "version_conflicts": {},
            "removal_order": [],
            "advance_metrics": {
                "rounds": 0,
                "objects_visited": 0,
                "neighbor_wakes": 0,
                "full_graph_scans": 0,
            },
        }
        self._runtime_error_keys = set()

    # ------------------------------------------------------------------
    # Manifest parsing and graph validation

    def _manifest_files(self):
        if not self.resources_dir.exists():
            return []
        files = [
            path for path in self.resources_dir.rglob("*.json")
            if path.is_file()
        ]
        return sorted(
            files,
            key=lambda path: path.relative_to(self.resources_dir).as_posix())

    def _manifest_payloads(self):
        items = []
        signature_parts = []
        files = self._manifest_files()
        for path in files:
            relative = path.relative_to(self.resources_dir).as_posix()
            try:
                raw = path.read_text(encoding="utf-8")
            except OSError as error:
                self._manifest_error(
                    E_MANIFEST_INVALID, "", relative, -1,
                    "cannot read manifest: %s" % error)
                continue
            signature_parts.append(relative)
            signature_parts.append(raw)
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError) as error:
                self._manifest_error(
                    E_MANIFEST_INVALID, "", relative, -1,
                    "invalid JSON: %s" % error)
                continue

            if isinstance(payload, dict) and isinstance(
                    payload.get("resources"), list):
                declared = payload["resources"]
            elif isinstance(payload, dict) and isinstance(
                    payload.get("items"), list):
                declared = payload["items"]
            elif isinstance(payload, list):
                declared = payload
            else:
                declared = [payload]

            for position, item in enumerate(declared):
                items.append((relative, position, item))
        self.manifest_signature = "\n".join(signature_parts)
        return items

    def _manifest_error(self, code, object_id, filename, order, message,
                        **extra):
        record = {
            "phase": "manifest",
            "code": code,
            "business_code": code,
            "object_id": object_id,
            "related_object_id": extra.pop("related_object_id", None),
            "object_ids": extra.pop("object_ids", []),
            "file": filename,
            "order": order,
            "message": message,
        }
        record.update(extra)
        self.manifest_errors.append(record)

    def _build_resources(self):
        items = self._manifest_payloads()
        seen_ids = {}
        parsed = []

        for global_order, (filename, position, item) in enumerate(items):
            if not isinstance(item, dict):
                self._manifest_error(
                    E_MANIFEST_INVALID, "", filename, position,
                    "resource declaration must be a JSON object")
                continue

            metadata = _section(item, "metadata")
            spec = _section(item, "spec")
            object_id = _first_present(
                item, ["object_id", "id", "uid", "name", "resource_id",
                       "object", "resource"])
            if object_id is None:
                object_id = _first_present(
                    metadata, ["name", "id", "uid"])
            if object_id is None or str(object_id).strip() == "":
                self._manifest_error(
                    E_MANIFEST_INVALID, "", filename, position,
                    "resource is missing object_id")
                continue
            object_id = str(object_id)

            if object_id in seen_ids:
                first = seen_ids[object_id]
                self._manifest_error(
                    E_DUP_ID, object_id, filename, position,
                    "duplicate object id; first declared at %s[%d]" % first,
                    duplicate_of={"file": first[0], "order": first[1]})
                continue
            seen_ids[object_id] = (filename, position)

            kind_value = _first_present(
                item, ["type", "kind", "resource_type", "object_type"])
            if kind_value is None:
                kind_value = _first_present(metadata, ["type", "kind"])
            if kind_value is None:
                self._manifest_error(
                    E_MANIFEST_INVALID, object_id, filename, position,
                    "resource is missing type")
                continue

            raw_finalizers_value = _first_present(
                item, ["finalizers"], default=None)
            if raw_finalizers_value is None:
                raw_finalizers_value = metadata.get("finalizers", [])
            raw_finalizers = _as_list(raw_finalizers_value)
            finalizers = []
            finalizer_seq = {}
            for finalizer_value in raw_finalizers:
                name, sequence = _extract_finalizer(finalizer_value)
                if not name or name in finalizer_seq:
                    continue
                finalizers.append(name)
                finalizer_seq[name] = sequence

            raw_dependencies = _first_present(
                item, ["depends_on", "dependencies", "references",
                       "upstream", "dependsOn", "refs"],
                default=None)
            if raw_dependencies is None:
                raw_dependencies = _first_present(
                    spec, ["depends_on", "dependencies", "references",
                           "upstream"],
                    default=[])
            dependencies = []
            for value in _as_list(raw_dependencies):
                reference = _extract_reference(value)
                if reference and reference not in dependencies:
                    dependencies.append(reference)

            cleanup_value = _first_present(
                item, ["expected_cleanup_seq", "cleanup_seq",
                       "expectedCleanupSeq", "cleanup_order"],
                default=None)
            if cleanup_value is None:
                cleanup_value = _first_present(
                    spec, ["expected_cleanup_seq", "cleanup_seq",
                           "cleanup_order"],
                    default=None)
            cleanup_sequence = _int_or_none(cleanup_value)
            cleanup_explicit = cleanup_sequence is not None
            if cleanup_sequence is None:
                cleanup_sequence = global_order

            resource = Resource(
                object_id=object_id,
                kind=_normalize_kind(kind_value),
                finalizers=finalizers,
                finalizer_seq=finalizer_seq,
                dependencies=dependencies,
                expected_cleanup_seq=cleanup_sequence,
                cleanup_seq_explicit=cleanup_explicit,
                manifest_file=filename,
                manifest_index=position,
                manifest_order=global_order,
            )
            parsed.append(resource)

        resources = {resource.object_id: resource for resource in parsed}
        for resource in parsed:
            for dependency in resource.dependencies:
                if dependency not in resources:
                    self._manifest_error(
                        E_DEP_UNKNOWN, resource.object_id,
                        resource.manifest_file, resource.manifest_index,
                        "dependency %s is not declared" % dependency,
                        missing_object_id=dependency,
                        related_object_id=dependency)

        cycle_nodes = self._find_cycle_nodes(resources)
        for object_id in sorted(
                cycle_nodes,
                key=lambda oid: (resources[oid].manifest_file,
                                 resources[oid].manifest_index,
                                 resources[oid].manifest_order)):
            resource = resources[object_id]
            self._manifest_error(
                E_DEP_CYCLE, object_id, resource.manifest_file,
                resource.manifest_index,
                "object participates in a dependency cycle")

        self.resources = resources
        self._rebuild_dependents_index()
        self._fill_default_cleanup_sequences()
        self.manifest_errors.sort(key=self._manifest_error_sort_key)
        return not self.manifest_errors

    def _find_cycle_nodes(self, resources):
        colors = {}
        stack = []
        cycle_nodes = set()

        def visit(object_id):
            colors[object_id] = 1
            stack.append(object_id)
            resource = resources[object_id]
            for dependency in resource.dependencies:
                if dependency not in resources:
                    continue
                color = colors.get(dependency, 0)
                if color == 0:
                    visit(dependency)
                elif color == 1:
                    try:
                        start = stack.index(dependency)
                    except ValueError:
                        start = 0
                    cycle_nodes.update(stack[start:])
            stack.pop()
            colors[object_id] = 2

        for object_id in sorted(
                resources,
                key=lambda oid: (resources[oid].manifest_file,
                                 resources[oid].manifest_index,
                                 resources[oid].manifest_order)):
            if colors.get(object_id, 0) == 0:
                visit(object_id)
        return cycle_nodes

    def _fill_default_cleanup_sequences(self):
        if not self.resources:
            return
        depths = {}
        visiting = set()

        def depth(object_id):
            if object_id in depths:
                return depths[object_id]
            if object_id in visiting:
                return 0
            visiting.add(object_id)
            resource = self.resources[object_id]
            dependency_depths = [
                depth(dep) for dep in resource.dependencies
                if dep in self.resources and dep != object_id
            ]
            value = 1 + max(dependency_depths) if dependency_depths else 0
            visiting.discard(object_id)
            depths[object_id] = value
            return value

        for object_id, resource in self.resources.items():
            if not resource.cleanup_seq_explicit:
                resource.expected_cleanup_seq = depth(object_id)

    @staticmethod
    def _manifest_error_sort_key(record):
        return (
            record.get("file", ""),
            record.get("order", -1),
            record.get("phase", ""),
            record.get("code", ""),
            record.get("object_id", ""),
        )

    # ------------------------------------------------------------------
    # State persistence

    @property
    def state_path(self):
        return self.state_dir / "kernel_state.json"

    @property
    def wal_path(self):
        return self.state_dir / "wal.jsonl"

    def _base_progress(self):
        return {
            "schema": "rescue-kernel-progress/v1",
            "manifest_signature": self.manifest_signature,
            "status": self.status,
            "event_seq": 0,
            "callback_counts": {},
            "finalizer_runs": {},
            "completion_trace": [],
            "delete_requests": {},
            "processed_events": {},
            "conflicts_seen": {},
            "version_conflicts": {},
            "removal_order": [],
        }

    def _load_state(self):
        if self.reset:
            self._remove_previous_outputs()
            return False
        if not self.state_path.exists():
            return False
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError) as error:
            self._manifest_error(
                E_STATE_CORRUPT, "", str(self.state_path), -1,
                "cannot load state, use --reset: %s" % error)
            return False
        stored_signature = payload.get("manifest_signature", "")
        if stored_signature and stored_signature != self.manifest_signature:
            # A changed graph must not inherit old finalizer progress.
            self._remove_previous_outputs()
            return False

        loaded_resources = {}
        for item in payload.get("resources", []):
            resource = Resource.from_dict(item)
            if resource.object_id in self.resources:
                loaded_resources[resource.object_id] = resource
        loaded_tombstones = {}
        for item in payload.get("tombstones", []):
            object_id = item.get("object_id", item.get("id", ""))
            if object_id:
                loaded_tombstones[str(object_id)] = item
        manifest_ids = set(self.resources)
        if (not set(loaded_resources).issubset(manifest_ids) or
                set(loaded_resources) | set(loaded_tombstones) !=
                manifest_ids):
            self._remove_previous_outputs()
            return False

        self.resources = loaded_resources
        self._rebuild_dependents_index()
        self.tombstones = loaded_tombstones
        self.logs = list(payload.get("logs", []))
        self.removal_order = list(payload.get("removal_order", []))
        self.manifest_errors = []
        self.runtime_errors = list(payload.get("diagnostics", []))
        self.conflicts = list(payload.get("conflicts", []))
        merged_progress = self._base_progress()
        merged_progress.update(payload.get("progress", {}))
        merged_progress["manifest_signature"] = self.manifest_signature
        self.progress = merged_progress
        self.status = self.progress.get("status", "NEW")
        self._rebuild_errors_from_diagnostics()
        self._replay_journal()
        return True

    def _rebuild_errors_from_diagnostics(self):
        self.manifest_errors = [
            item for item in self.runtime_errors
            if item.get("phase") == "manifest"
        ]
        self.runtime_errors = [
            item for item in self.runtime_errors
            if item.get("phase") != "manifest"
        ]
        self._runtime_error_keys = {
            (
                item.get("code"),
                item.get("event_index"),
                item.get("object_id"),
                item.get("related_object_id"),
                item.get("message"),
            )
            for item in self.runtime_errors
        }

    def _remove_previous_outputs(self):
        if not self.state_dir.exists():
            return
        names = [
            "kernel_state.json",
            "objects.json",
            "tombstones.json",
            "progress.json",
            "events.json",
            "events.jsonl",
            "wal.jsonl",
            "errors.json",
            "report.json",
            "failure.json",
            "benchmark.json",
        ]
        for name in names:
            path = self.state_dir / name
            if path.exists() and path.is_file():
                path.unlink()
        full_reference = self.state_dir / "full-reference"
        if full_reference.exists():
            _remove_tree(full_reference)

    def _state_payload(self):
        self.progress["status"] = self.status
        self.progress["manifest_signature"] = self.manifest_signature
        self.progress["removal_order"] = list(self.removal_order)
        return {
            "schema": "rescue-kernel-state/v1",
            "manifest_signature": self.manifest_signature,
            "status": self.status,
            "resources": [
                resource.to_dict()
                for resource in sorted(
                    self.resources.values(),
                    key=lambda item: item.manifest_order)
            ],
            "tombstones": [
                dict(item) for item in self.tombstones.values()
            ],
            "logs": list(self.logs),
            "removal_order": list(self.removal_order),
            "progress": self.progress,
            "diagnostics": self.manifest_errors + self.runtime_errors,
            "conflicts": self.conflicts,
        }

    def _save_state(self, derive=True):
        if not self.checkpoint:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        payload = self._state_payload()
        _atomic_json(self.state_path, payload)
        if self.wal_path.exists():
            self.wal_path.unlink()
        if not derive or not self.write_outputs:
            return
        _atomic_json(
            self.state_dir / "objects.json",
            payload["resources"])
        _atomic_json(
            self.state_dir / "tombstones.json",
            payload["tombstones"])
        _atomic_json(
            self.state_dir / "progress.json",
            self.progress)
        _atomic_json(
            self.state_dir / "events.json",
            self.logs)
        _write_jsonl(self.state_dir / "events.jsonl", self.logs)
        _atomic_json(
            self.state_dir / "errors.json",
            self._sorted_diagnostics())

    def _append_journal(self, kind, **fields):
        """Append one durable step record without rewriting the full state."""
        if not self.checkpoint:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        record = {"kind": kind}
        record.update(fields)
        line = json.dumps(
            record, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"))
        with self.wal_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def _replay_journal(self):
        if not self.wal_path.exists():
            return
        try:
            lines = self.wal_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        existing_log_seqs = {
            int(record.get("seq", 0)) for record in self.logs
        }
        trace_keys = set()
        for item in self.progress.get("completion_trace", []):
            trace_keys.add((item.get("object_id"), item.get("finalizer")))

        def append_log(record):
            if not isinstance(record, dict):
                return
            sequence = int(record.get("seq", 0))
            if sequence not in existing_log_seqs:
                self.logs.append(record)
                existing_log_seqs.add(sequence)
            self.progress["event_seq"] = max(
                int(self.progress.get("event_seq", 0)), sequence)

        for line in lines:
            try:
                record = json.loads(line)
            except (TypeError, ValueError):
                continue
            kind = record.get("kind")
            object_id = record.get("object_id")
            if kind == "accepted":
                resource = self.resources.get(object_id)
                if resource is not None:
                    if resource.deleted_at is None:
                        resource.deleted_at = record.get("deleted_at")
                    resource.version = max(
                        resource.version, int(record.get("version", 0)))
                    resource.state = record.get(
                        "state", STATE_PENDING)
                    request_id = record.get("request_id")
                    if request_id and not any(
                            item.get("request_id") == request_id
                            for item in resource.deletion_requests):
                        resource.deletion_requests.append({
                            "request_id": request_id,
                            "logical_time": record.get("logical_time"),
                        })
                request_key = record.get("request_key")
                if request_key:
                    self.progress["delete_requests"][request_key] = dict(
                        record.get("request_record", {}))
                append_log(record.get("log"))
            elif kind == "success":
                resource = self.resources.get(object_id)
                if resource is not None:
                    finalizer = record.get("finalizer")
                    if finalizer in resource.finalizers:
                        resource.finalizers.remove(finalizer)
                    if finalizer not in resource.completed_finalizers:
                        resource.completed_finalizers.append(finalizer)
                    resource.version = max(
                        resource.version, int(record.get("version", 0)))
                    resource.state = record.get(
                        "state", STATE_PENDING)
                    self.progress["callback_counts"][object_id] = dict(
                        record.get("callback_counts", {}))
                    run_record = record.get("finalizer_run")
                    if isinstance(run_record, dict):
                        self.progress["finalizer_runs"].setdefault(
                            object_id, {})[finalizer] = run_record
                        trace_key = (object_id, finalizer)
                        if trace_key not in trace_keys:
                            self.progress["completion_trace"].append(
                                run_record)
                            trace_keys.add(trace_key)
                append_log(record.get("log"))
            elif kind == "removed":
                resource = self.resources.pop(object_id, None)
                tombstone = record.get("tombstone")
                if isinstance(tombstone, dict):
                    self.tombstones[object_id] = tombstone
                removal_index = int(record.get("removal_index", 0))
                if object_id not in self.removal_order:
                    if removal_index <= len(self.removal_order):
                        self.removal_order.insert(
                            removal_index, object_id)
                    else:
                        self.removal_order.append(object_id)
                for request in self.progress["delete_requests"].values():
                    if request.get("object_id") == object_id and \
                            request.get("status") == "ACTIVE":
                        request["status"] = "COMPLETED"
                append_log(record.get("log"))
            elif kind == "log":
                append_log(record.get("log"))
        self._rebuild_dependents_index()

    # ------------------------------------------------------------------
    # Event parsing and mutation

    def _load_events(self):
        if not self.events_path.exists():
            self._runtime_error(
                E_EVENT_INVALID, "", None, None,
                "events file does not exist: %s" % self.events_path)
            return False
        try:
            raw_text = self.events_path.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
        except (OSError, TypeError, ValueError) as error:
            try:
                payload = [
                    json.loads(line) for line in raw_text.splitlines()
                    if line.strip()
                ]
            except (NameError, TypeError, ValueError):
                self._runtime_error(
                    E_EVENT_INVALID, "", None, None,
                    "cannot parse events file: %s" % error)
                return False
        if isinstance(payload, dict):
            raw_events = _first_present(
                payload, ["events", "event_stream", "stream"], default=[])
        else:
            raw_events = payload
        if not isinstance(raw_events, list):
            self._runtime_error(
                E_EVENT_INVALID, "", None, None,
                "events file must contain a list or an events list")
            return False

        normalized = []
        for index, event in enumerate(raw_events):
            if not isinstance(event, dict):
                self._runtime_error(
                    E_EVENT_INVALID, "", index, None,
                    "event must be a JSON object")
                continue
            action_value = _first_present(
                event, ["action", "event", "type", "op", "operation", "kind"])
            action = str(action_value or "").strip().lower()
            if not action:
                self._runtime_error(
                    E_EVENT_INVALID, self._event_object_id(event), index,
                    event.get("logical_time", event.get("time",
                                                        event.get("at"))),
                    "event is missing action")
                continue
            if action not in (DELETE_ACTIONS | ADD_ACTIONS | REVOKE_ACTIONS |
                              UPDATE_ACTIONS):
                self._runtime_error(
                    E_EVENT_INVALID, self._event_object_id(event), index,
                    event.get("logical_time", event.get("time",
                                                        event.get("at"))),
                    "unknown event action %s" % action)
                continue
            time_value = _first_present(
                event, ["logical_time", "logical", "time", "timestamp",
                        "at", "tick"],
                default=index)
            request_id = _first_present(
                event, ["request_id", "request", "req_id", "requestId",
                        "request_no"],
                default="event-%d" % (index + 1))
            normalized.append({
                "index": index,
                "action": action,
                "time": time_value,
                "time_key": _logical_key(time_value),
                "request_id": str(request_id),
                "raw": event,
                "fingerprint": "%d:%s" % (index, _canonical_event(event)),
            })
        self.events = sorted(
            normalized, key=lambda event: (event["time_key"], event["index"]))
        return True

    @staticmethod
    def _event_object_id(event):
        value = _first_present(
            event, ["object_id", "target_id", "target", "uid", "resource_id",
                    "id", "dependent_id", "dependent", "object", "resource",
                    "subject", "from"],
            default="")
        return str(value) if value is not None else ""

    @staticmethod
    def _event_dependency(event):
        value = _first_present(
            event, ["reference", "dependency", "dependencies", "depends_on",
                    "upstream", "ref", "reference_id", "related_object_id",
                    "to"])
        return _extract_reference(value)

    @staticmethod
    def _event_dependent(event):
        value = _first_present(
            event, ["dependent_id", "dependent", "dependent_object_id",
                    "client_id", "from"])
        return str(value) if value is not None else None

    @staticmethod
    def _event_upstream(event):
        value = _first_present(
            event, ["upstream_id", "upstream_object_id", "reference_id",
                    "reference", "dependency", "depends_on", "to"])
        return _extract_reference(value)

    def _runtime_error(self, code, object_id, event_index, logical_time,
                       message, **extra):
        key = (
            code,
            event_index,
            object_id,
            extra.get("related_object_id"),
            message,
        )
        if key in self._runtime_error_keys:
            return
        self._runtime_error_keys.add(key)
        record = {
            "phase": "runtime",
            "code": code,
            "business_code": code,
            "object_id": object_id,
            "related_object_id": extra.pop("related_object_id", None),
            "object_ids": extra.pop("object_ids", []),
            "event_index": event_index,
            "logical_time": logical_time,
            "event_order": event_index,
            "message": message,
        }
        record.update(extra)
        self.runtime_errors.append(record)

    def _event_processed(self, event):
        return bool(self.progress["processed_events"].get(
            event["fingerprint"]))

    def _mark_event_processed(self, event):
        self.progress["processed_events"][event["fingerprint"]] = True
        self.progress["event_seq"] = int(
            self.progress.get("event_seq", 0)) + 1

    def _live_dependents(self, object_id):
        result = []
        for dependent_id in sorted(self.dependents_index.get(object_id, set())):
            dependent = self.resources.get(dependent_id)
            if dependent and object_id in dependent.dependencies:
                result.append(dependent_id)
        return result

    def _dependents(self):
        return self.dependents_index

    def _rebuild_dependents_index(self):
        graph = {object_id: set() for object_id in self.resources}
        for resource in self.resources.values():
            for dependency in resource.dependencies:
                if dependency in self.resources:
                    graph[dependency].add(resource.object_id)
        self.dependents_index = graph

    def _add_dependency_edge(self, dependent, upstream_id):
        if upstream_id not in dependent.dependencies:
            dependent.dependencies.append(upstream_id)
        self.dependents_index.setdefault(upstream_id, set()).add(
            dependent.object_id)

    def _remove_dependency_edge(self, dependent, upstream_id):
        if upstream_id in dependent.dependencies:
            dependent.dependencies.remove(upstream_id)
        self.dependents_index.setdefault(upstream_id, set()).discard(
            dependent.object_id)

    def _direct_neighbors(self, object_id):
        resource = self.resources.get(object_id)
        neighbors = set()
        if resource:
            neighbors.update(
                dep for dep in resource.dependencies
                if dep in self.resources)
        neighbors.update(
            dep for dep in self.dependents_index.get(object_id, set())
            if dep in self.resources)
        neighbors.discard(object_id)
        return neighbors

    def _would_create_cycle(self, dependent_id, upstream_id):
        if dependent_id == upstream_id:
            return True
        pending = [upstream_id]
        seen = set()
        while pending:
            current = pending.pop()
            if current == dependent_id:
                return True
            if current in seen:
                continue
            seen.add(current)
            resource = self.resources.get(current)
            if not resource:
                continue
            pending.extend(
                dependency for dependency in resource.dependencies
                if dependency in self.resources and dependency not in seen)
        return False

    def _dependency_pair(self, event):
        raw = event["raw"]
        object_id = self._event_object_id(raw)
        dependent = self._event_dependent(raw)
        upstream = self._event_upstream(raw)
        if dependent and upstream:
            return dependent, upstream
        if event["action"] in ADD_ACTIONS:
            if dependent and object_id and dependent != object_id:
                return dependent, object_id
            return object_id, self._event_dependency(raw)
        # revoke events may name the referenced object first.
        if object_id and dependent:
            return dependent, object_id
        return object_id, self._event_dependency(raw)

    def _apply_mutation(self, event):
        raw = event["raw"]
        affected = {}
        if event["action"] in ADD_ACTIONS:
            dependent_id, upstream_id = self._dependency_pair(event)
            if not dependent_id or not upstream_id:
                self._runtime_error(
                    E_EVENT_INVALID, dependent_id or "", event["index"],
                    event["time"],
                    "add_dependency needs a dependent and an upstream id")
                return affected
            dependent = self.resources.get(dependent_id)
            upstream = self.resources.get(upstream_id)
            if dependent is None:
                if dependent_id in self.tombstones:
                    return affected
                self._runtime_error(
                    E_DEP_UNKNOWN, dependent_id, event["index"], event["time"],
                    "dependent object is not active",
                    missing_object_id=dependent_id,
                    related_object_id=upstream_id)
                return affected
            if upstream is None:
                self._runtime_error(
                    E_DEP_UNKNOWN, dependent_id, event["index"], event["time"],
                    "referenced object %s is not active" % upstream_id,
                    missing_object_id=upstream_id,
                    related_object_id=upstream_id)
                return affected
            affected[dependent_id] = None
            affected[upstream_id] = None
            if self._event_processed(event):
                return affected
            if upstream_id in dependent.dependencies:
                self._mark_event_processed(event)
                return affected
            if self._would_create_cycle(dependent_id, upstream_id):
                self._runtime_error(
                    E_DEP_CYCLE, dependent_id, event["index"], event["time"],
                    "adding %s -> %s would create a dependency cycle" %
                    (dependent_id, upstream_id),
                    related_object_id=upstream_id,
                    object_ids=[dependent_id, upstream_id])
                return affected
            self._add_dependency_edge(dependent, upstream_id)
            dependent.version += 1
            self._mark_event_processed(event)
            return affected

        if event["action"] in REVOKE_ACTIONS:
            dependent_id, upstream_id = self._dependency_pair(event)
            if not dependent_id or not upstream_id:
                self._runtime_error(
                    E_EVENT_INVALID, dependent_id or "", event["index"],
                    event["time"],
                    "revoke_reference needs a dependent and an upstream id")
                return affected
            dependent = self.resources.get(dependent_id)
            if dependent is None:
                if dependent_id in self.tombstones:
                    return affected
                self._runtime_error(
                    E_DEP_UNKNOWN, dependent_id, event["index"], event["time"],
                    "dependent object is not active",
                    missing_object_id=dependent_id,
                    related_object_id=upstream_id)
                return affected
            affected[dependent_id] = None
            if upstream_id in self.resources:
                affected[upstream_id] = None
            if self._event_processed(event):
                return affected
            if upstream_id in dependent.dependencies:
                self._remove_dependency_edge(dependent, upstream_id)
                dependent.version += 1
            self._mark_event_processed(event)
            return affected

        if event["action"] in UPDATE_ACTIONS:
            object_id = self._event_object_id(raw)
            resource = self.resources.get(object_id)
            if resource is None:
                if object_id and object_id not in self.tombstones:
                    self._runtime_error(
                        E_DEP_UNKNOWN, object_id, event["index"],
                        event["time"], "update target is not active",
                        missing_object_id=object_id)
                return affected
            affected[object_id] = None
            for dependency in resource.dependencies:
                affected[dependency] = None
            for dependent in self.dependents_index.get(object_id, set()):
                affected[dependent] = None
            if self._event_processed(event):
                return affected

            expected_version = _int_or_none(_first_present(
                raw, ["expected_version", "base_version", "version_before"]))
            if expected_version is not None and expected_version != \
                    resource.version:
                self.progress["version_conflicts"][object_id] = int(
                    self.progress["version_conflicts"].get(object_id, 0)) + 1

            patch = raw.get("patch") if isinstance(raw.get("patch"), dict) \
                else {}

            new_finalizers = _first_present(
                raw, ["finalizers"], default=patch.get("finalizers"))
            if isinstance(new_finalizers, list):
                completed = set(resource.completed_finalizers)
                deduped = []
                sequence_map = {}
                for value in new_finalizers:
                    name, sequence = _extract_finalizer(value)
                    if name and name not in completed and name not in deduped:
                        deduped.append(name)
                        sequence_map[name] = sequence
                resource.finalizers = deduped
                resource.finalizer_seq.update(sequence_map)

            new_dependencies = _first_present(
                raw, ["dependencies", "depends_on"],
                default=patch.get("dependencies",
                                  patch.get("depends_on")))
            if new_dependencies is not None:
                candidate_dependencies = []
                for value in _as_list(new_dependencies):
                    reference = _extract_reference(value)
                    if reference and reference not in candidate_dependencies:
                        candidate_dependencies.append(reference)
                invalid = [
                    dependency for dependency in candidate_dependencies
                    if dependency not in self.resources
                ]
                if invalid:
                    self._runtime_error(
                        E_DEP_UNKNOWN, object_id, event["index"],
                        event["time"],
                        "update references unknown objects: %s" %
                        ", ".join(sorted(invalid)),
                        missing_object_id=invalid[0],
                        related_object_id=invalid[0])
                else:
                    old_dependencies = list(resource.dependencies)
                    for dependency in old_dependencies:
                        self._remove_dependency_edge(resource, dependency)
                    resource.dependencies = candidate_dependencies
                    for dependency in candidate_dependencies:
                        self._add_dependency_edge(resource, dependency)
                    for dependency in candidate_dependencies:
                        affected[dependency] = None

            cleanup_value = _first_present(
                raw, ["expected_cleanup_seq", "cleanup_seq"],
                default=patch.get("expected_cleanup_seq"))
            cleanup_value = _int_or_none(cleanup_value)
            if cleanup_value is not None:
                resource.expected_cleanup_seq = cleanup_value
                resource.cleanup_seq_explicit = True

            explicit_version = _int_or_none(raw.get("version"))
            if explicit_version is not None and explicit_version > \
                    resource.version:
                resource.version = explicit_version
            else:
                resource.version += 1
            self._mark_event_processed(event)
            return affected

        return affected

    def _event_expected_version(self, event, resource):
        raw = event["raw"]
        return _int_or_none(_first_present(
            raw, ["expected_version", "base_version", "version_before"]))

    # ------------------------------------------------------------------
    # Event buckets, conflict detection and queued advancement

    def _process_bucket(self, bucket):
        raw_time = bucket[0]["time"]
        self.current_time = raw_time

        delete_events = [
            event for event in bucket if event["action"] in DELETE_ACTIONS
        ]
        add_events = [
            event for event in bucket if event["action"] in ADD_ACTIONS
        ]
        conflict_delete_indices = set()
        for delete_event in delete_events:
            target_id = self._event_object_id(delete_event["raw"])
            for add_event in add_events:
                dependent_id, upstream_id = self._dependency_pair(add_event)
                if target_id and upstream_id == target_id:
                    conflict_delete_indices.add(delete_event["index"])
                    self._record_delete_conflict(
                        target_id, dependent_id or "",
                        delete_event, add_event, raw_time)

        start_versions = {}
        for event in bucket:
            if event["action"] in DELETE_ACTIONS:
                object_id = self._event_object_id(event["raw"])
            elif event["action"] in ADD_ACTIONS | REVOKE_ACTIONS:
                object_id, upstream_id = self._dependency_pair(event)
                if upstream_id and upstream_id not in start_versions:
                    upstream_resource = self.resources.get(upstream_id)
                    if upstream_resource:
                        start_versions[upstream_id] = upstream_resource.version
            else:
                object_id = self._event_object_id(event["raw"])
            if object_id and object_id not in start_versions:
                resource = self.resources.get(object_id)
                if resource:
                    start_versions[object_id] = resource.version

        affected = {}
        delete_targets_seen = set()
        # Mutations are applied before deletion advancement at the same logical
        # time.  This gives deterministic "concurrent update" semantics: a
        # delete ticket captured at bucket entry sees the newer version and
        # takes the backoff/retry path.
        for event in bucket:
            if event["action"] in DELETE_ACTIONS:
                continue
            mutated = self._apply_mutation(event)
            for object_id in mutated:
                if object_id in affected:
                    continue
                expected = start_versions.get(object_id)
                if expected is None:
                    resource = self.resources.get(object_id)
                    expected = resource.version if resource else None
                affected[object_id] = {
                    "expected_version": expected,
                    "request_id": event["request_id"],
                }

        for event in bucket:
            if event["action"] not in DELETE_ACTIONS:
                continue
            target_id = self._event_object_id(event["raw"])
            request_key = "%s|%s" % (event["request_id"], target_id)
            if event["index"] in conflict_delete_indices:
                request_record = self.progress["delete_requests"].setdefault(
                    request_key, {
                        "object_id": target_id,
                        "request_id": event["request_id"],
                        "status": "CONFLICT",
                        "logical_time": raw_time,
                    })
                request_record["status"] = "CONFLICT"
                continue
            if not target_id:
                self._runtime_error(
                    E_EVENT_INVALID, "", event["index"], raw_time,
                    "delete event is missing object_id")
                continue
            if target_id in delete_targets_seen:
                request_record = self.progress["delete_requests"].setdefault(
                    request_key, {
                        "object_id": target_id,
                        "request_id": event["request_id"],
                        "status": "ACTIVE",
                        "logical_time": raw_time,
                    })
                request_record["status"] = "ACTIVE"
                continue
            delete_targets_seen.add(target_id)
            resource = self.resources.get(target_id)
            if resource is None:
                request_record = self.progress["delete_requests"].setdefault(
                    request_key, {
                        "object_id": target_id,
                        "request_id": event["request_id"],
                        "status": "COMPLETED",
                        "logical_time": raw_time,
                    })
                if target_id in self.tombstones:
                    request_record["status"] = "COMPLETED"
                else:
                    request_record["status"] = "UNKNOWN"
                    self._runtime_error(
                        E_DEP_UNKNOWN, target_id, event["index"], raw_time,
                        "delete target is not declared or active",
                        missing_object_id=target_id)
                continue

            request_record = self.progress["delete_requests"].setdefault(
                request_key, {
                    "object_id": target_id,
                    "request_id": event["request_id"],
                    "status": "ACTIVE",
                    "logical_time": raw_time,
                })
            request_record["status"] = "ACTIVE"
            first_mark = resource.deleted_at is None
            if first_mark:
                resource.deleted_at = raw_time
                resource.state = STATE_PENDING
                resource.version += 1
                resource.deletion_requests.append({
                    "request_id": event["request_id"],
                    "logical_time": raw_time,
                })
                self._append_log(
                    target_id, event["request_id"], raw_time, None,
                    RESULT_ACCEPTED, None, resource)
                self._append_journal(
                    "accepted",
                    object_id=target_id,
                    request_id=event["request_id"],
                    request_key=request_key,
                    request_record=dict(request_record),
                    deleted_at=resource.deleted_at,
                    version=resource.version,
                    state=resource.state,
                    logical_time=raw_time,
                    log=self.logs[-1],
                )

            explicit_expected = self._event_expected_version(event, resource)
            if explicit_expected is None:
                base = start_versions.get(target_id, resource.version)
                expected = base + (1 if first_mark else 0)
            else:
                expected = explicit_expected + (1 if first_mark else 0)
            affected[target_id] = {
                "expected_version": expected,
                "request_id": event["request_id"],
            }

        if self.scan_mode == "full":
            for object_id, resource in self.resources.items():
                if resource.deleted_at is not None:
                    affected.setdefault(object_id, None)

        self._drain_queue(affected, raw_time)

    def _record_delete_conflict(self, target_id, dependent_id, delete_event,
                                add_event, raw_time):
        fingerprint = "%s|%s|%s|%s" % (
            target_id, dependent_id, delete_event["request_id"],
            add_event["fingerprint"])
        if self.progress["conflicts_seen"].get(fingerprint):
            return
        self.progress["conflicts_seen"][fingerprint] = True
        record = {
            "code": E_DEL_CONFLICT,
            "business_code": E_DEL_CONFLICT,
            "object_id": target_id,
            "related_object_id": dependent_id,
            "object_ids": [target_id, dependent_id],
            "request_id": delete_event["request_id"],
            "add_request_id": add_event["request_id"],
            "logical_time": raw_time,
            "event_index": delete_event["index"],
            "add_event_index": add_event["index"],
            "message": (
                "%s is deleted at the same logical time that %s adds a "
                "reverse dependency on it" % (target_id, dependent_id)
            ),
        }
        self.conflicts.append(record)
        self.runtime_errors.append({
            "phase": "runtime",
            "code": E_DEL_CONFLICT,
            "business_code": E_DEL_CONFLICT,
            "object_id": target_id,
            "related_object_id": dependent_id,
            "object_ids": [target_id, dependent_id],
            "event_index": delete_event["index"],
            "logical_time": raw_time,
            "event_order": delete_event["index"],
            "message": record["message"],
        })

    def _queue_sort_key(self, object_id):
        resource = self.resources.get(object_id)
        if resource is None:
            return (0, 0, object_id)
        # Dependents have a larger cleanup depth and must be attempted first.
        return (-resource.expected_cleanup_seq,
                resource.manifest_order,
                object_id)

    def _drain_queue(self, affected, raw_time):
        queued = {}
        for object_id, ticket in affected.items():
            if object_id in self.resources:
                queued[object_id] = ticket

        rounds = 0
        metrics = self.progress.setdefault("advance_metrics", {
            "rounds": 0,
            "objects_visited": 0,
            "neighbor_wakes": 0,
            "full_graph_scans": 0,
        })
        while queued:
            rounds += 1
            metrics["rounds"] = int(metrics.get("rounds", 0)) + 1
            metrics["objects_visited"] = int(
                metrics.get("objects_visited", 0)) + len(queued)
            if rounds > 1000000:
                self._runtime_error(
                    E_EVENT_INVALID, "", None, raw_time,
                    "advancement safety limit reached")
                break
            next_queued = {}
            progress_made = False
            heap = []
            for object_id in queued:
                heapq.heappush(
                    heap, (self._queue_sort_key(object_id), object_id))
            while heap:
                _, object_id = heapq.heappop(heap)
                ticket = queued.get(object_id)
                expected = None
                request_id = None
                if isinstance(ticket, dict):
                    expected = ticket.get("expected_version")
                    request_id = ticket.get("request_id")
                outcome, neighbors = self._advance_one(
                    object_id, request_id, expected, raw_time)
                if outcome == "SUCCESS":
                    progress_made = True
                    next_queued[object_id] = None
                elif outcome == "RETRY":
                    resource = self.resources.get(object_id)
                    next_queued[object_id] = {
                        "expected_version":
                            resource.version if resource else None,
                        "request_id": request_id,
                    }
                elif outcome == "REMOVED":
                    progress_made = True
                    for neighbor in neighbors:
                        if neighbor in self.resources:
                            next_queued.setdefault(neighbor, None)
                            metrics["neighbor_wakes"] = int(
                                metrics.get("neighbor_wakes", 0)) + 1

            if self.scan_mode == "full" and progress_made:
                metrics["full_graph_scans"] = int(
                    metrics.get("full_graph_scans", 0)) + 1
                for object_id, resource in self.resources.items():
                    if resource.deleted_at is not None:
                        next_queued.setdefault(object_id, None)
            queued = next_queued

    # ------------------------------------------------------------------
    # Per-object state machine

    def _advance_one(self, object_id, request_id, expected_version, raw_time):
        resource = self.resources.get(object_id)
        if resource is None or resource.deleted_at is None:
            return "NOOP", []
        if request_id is None and resource.deletion_requests:
            request_id = resource.deletion_requests[-1].get("request_id")

        if expected_version is not None and \
                expected_version != resource.version:
            self.progress["version_conflicts"][object_id] = int(
                self.progress["version_conflicts"].get(object_id, 0)) + 1
            self._append_log(
                object_id, request_id, raw_time, resource.next_finalizer(),
                RESULT_VERSION_CONFLICT,
                "version changed from %s to %s" %
                (expected_version, resource.version), resource,
                backoff_seq=self.progress["version_conflicts"][object_id])
            self._append_journal("log", log=self.logs[-1])
            return "RETRY", []

        blockers = self._live_dependents(object_id)
        if blockers:
            self._set_blocked(resource, blockers, raw_time)
            self._append_log(
                object_id, request_id, raw_time, resource.next_finalizer(),
                RESULT_BLOCKED, resource.blocking_reason, resource)
            self._append_journal("log", log=self.logs[-1])
            return "BLOCKED", []

        if resource.finalizers:
            resource.blocking_reason = None
            resource.blocking_dependencies = []
            resource.dependency_chains = []
            resource.state = STATE_PENDING
            finalizer = resource.finalizers[0]
            self._maybe_inject_before(resource, finalizer)
            callback_counts = self.progress["callback_counts"].setdefault(
                object_id, {})
            callback_counts[finalizer] = int(
                callback_counts.get(finalizer, 0)) + 1
            try:
                self._invoke_callback(resource, finalizer)
            except Exception as error:
                callback_counts[finalizer] = max(
                    0, callback_counts[finalizer] - 1)
                self._save_state()
                raise CallbackFailure(object_id, finalizer, error)

            resource.finalizers.pop(0)
            resource.completed_finalizers.append(finalizer)
            resource.version += 1
            resource.state = STATE_PENDING
            run_record = {
                "object_id": object_id,
                "finalizer": finalizer,
                "request_id": request_id,
                "logical_time": raw_time,
                "version": resource.version,
            }
            self.progress["finalizer_runs"].setdefault(
                object_id, {})[finalizer] = run_record
            self.progress["completion_trace"].append(run_record)
            self._append_log(
                object_id, request_id, raw_time, finalizer, RESULT_SUCCESS,
                None, resource)
            self._append_journal(
                "success",
                object_id=object_id,
                finalizer=finalizer,
                version=resource.version,
                state=resource.state,
                callback_counts=dict(callback_counts),
                finalizer_run=run_record,
                log=self.logs[-1],
            )
            self.session_callbacks += 1
            self._maybe_inject_after(resource, finalizer)
            return "SUCCESS", []

        # Finalizer list is empty.  Removal is deliberately a separate
        # advancement so the last successful cleanup always has a durable
        # intermediate state.
        neighbors = self._remove_resource(resource, raw_time, request_id)
        return "REMOVED", neighbors

    def _invoke_callback(self, resource, finalizer):
        if self.callback is None:
            return None
        return self.callback(resource, finalizer)

    def _maybe_inject_before(self, resource, finalizer):
        if not self._fail_before_parts:
            return
        object_id, target_finalizer = self._fail_before_parts
        matches_object = not object_id or object_id == resource.object_id
        matches_finalizer = (not target_finalizer or
                             target_finalizer == finalizer)
        if matches_object and matches_finalizer:
            raise InjectedFailure(
                resource.object_id, finalizer,
                "injected failure before finalizer %s" % finalizer)

    def _maybe_inject_after(self, resource, finalizer):
        if self.fail_after_callbacks is None:
            return
        if self.session_callbacks >= int(self.fail_after_callbacks):
            raise InjectedFailure(
                resource.object_id, finalizer,
                "injected failure after %d callback(s)" %
                self.session_callbacks)

    def _set_blocked(self, resource, blockers, raw_time):
        resource.state = STATE_BLOCKED
        resource.blocking_dependencies = list(blockers)
        resource.dependency_chains = self._blocking_chains(
            resource.object_id, blockers)
        if resource.finalizers:
            prefix = "waiting for finalizer(s) %s; " % ", ".join(
                resource.finalizers)
        else:
            prefix = "finalizers complete; "
        chain_text = "; ".join(
            " -> ".join(chain) for chain in resource.dependency_chains)
        resource.blocking_reason = (
            "%slive dependent object(s) %s still reference it%s" % (
                prefix, ", ".join(blockers),
                (": " + chain_text) if chain_text else "")
        )

    def _blocking_chains(self, object_id, blockers):
        dependents = self.dependents_index
        chains = []

        def walk(path):
            if len(chains) >= 128:
                return
            current = path[-1]
            next_nodes = sorted(
                node for node in dependents.get(current, set())
                if node in self.resources and node not in path)
            if not next_nodes:
                if len(path) > 1:
                    chains.append(list(path))
                return
            for node in next_nodes:
                walk(path + [node])

        for blocker in blockers:
            probe = [object_id]
            if blocker != object_id and blocker in self.resources:
                probe.append(blocker)
                walk(probe)
            elif blocker == object_id:
                chains.append([object_id])
        return chains

    def _remove_resource(self, resource, raw_time, request_id):
        neighbors = self._direct_neighbors(resource.object_id)
        for dependency in resource.dependencies:
            self.dependents_index.get(dependency, set()).discard(
                resource.object_id)
        for dependent_id in list(
                self.dependents_index.get(resource.object_id, set())):
            dependent = self.resources.get(dependent_id)
            if dependent and resource.object_id in dependent.dependencies:
                dependent.dependencies.remove(resource.object_id)
        self.dependents_index.pop(resource.object_id, None)
        resource.blocking_reason = None
        resource.blocking_dependencies = []
        resource.dependency_chains = []
        resource.version += 1
        resource.state = STATE_REMOVED
        resource.removed_at = raw_time
        resource.removal_index = len(self.removal_order)
        self.removal_order.append(resource.object_id)
        record = resource.to_dict()
        record["state"] = STATE_REMOVED
        record["removed_at"] = raw_time
        record["removal_index"] = resource.removal_index
        self.tombstones[resource.object_id] = record
        del self.resources[resource.object_id]
        for request in self.progress["delete_requests"].values():
            if request.get("object_id") == resource.object_id and \
                    request.get("status") == "ACTIVE":
                request["status"] = "COMPLETED"
        self._append_log(
            resource.object_id, request_id, raw_time, None, RESULT_REMOVED,
            None, resource)
        self._append_journal(
            "removed",
            object_id=resource.object_id,
            removal_index=resource.removal_index,
            tombstone=record,
            logical_time=raw_time,
            log=self.logs[-1],
        )
        return neighbors

    # ------------------------------------------------------------------
    # Logs and reports

    def _append_log(self, object_id, request_id, logical_time, finalizer,
                    result, blocking_reason, resource, backoff_seq=0):
        self.progress["event_seq"] = int(
            self.progress.get("event_seq", 0)) + 1
        record = {
            "seq": self.progress["event_seq"],
            "logical_time": logical_time,
            "time_order": str(_logical_key(logical_time)),
            "object_id": object_id,
            "request_id": request_id,
            "finalizer": finalizer,
            "result": result,
            "blocking_reason": blocking_reason,
            "remaining_finalizers": len(resource.finalizers),
            "state": resource.state,
            "version": resource.version,
            "backoff_seq": backoff_seq,
            "completed_finalizers": list(resource.completed_finalizers),
            "blocking_dependencies": list(
                resource.blocking_dependencies),
            "dependency_chains": [list(chain)
                                  for chain in resource.dependency_chains],
        }
        self.logs.append(record)

    def _sorted_diagnostics(self):
        manifest = sorted(
            self.manifest_errors, key=self._manifest_error_sort_key)
        runtime = sorted(
            self.runtime_errors,
            key=lambda item: (
                _logical_key(item.get("logical_time"))
                if item.get("logical_time") is not None else (2, ""),
                item.get("event_order", 1000000000),
                item.get("code", ""),
                item.get("object_id", ""),
            ))
        return manifest + runtime

    def _report_object(self, resource_or_record):
        if isinstance(resource_or_record, Resource):
            return resource_or_record.to_dict()
        record = dict(resource_or_record)
        record["type"] = record.get("type", record.get("kind", ""))
        record["kind"] = record.get("type", record.get("kind", ""))
        return record

    def _refresh_blocked_descriptions(self):
        for resource in self.resources.values():
            if resource.deleted_at is None:
                resource.state = STATE_NORMAL
                resource.blocking_reason = None
                resource.blocking_dependencies = []
                resource.dependency_chains = []
                continue
            blockers = self._live_dependents(resource.object_id)
            if blockers:
                self._set_blocked(resource, blockers, resource.deleted_at)
            else:
                resource.blocking_reason = None
                resource.blocking_dependencies = []
                resource.dependency_chains = []
                if resource.state != STATE_REMOVED:
                    resource.state = STATE_PENDING

    def _callback_total(self):
        total = 0
        counts = self.progress.get("callback_counts", {})
        for per_object in counts.values():
            for value in per_object.values():
                total += int(value)
        return total

    def _object_state_map(self):
        states = {}
        for object_id, resource in self.resources.items():
            states[object_id] = resource.state
        for object_id, record in self.tombstones.items():
            states[object_id] = record.get("state", STATE_REMOVED)
        return states

    def _per_object_callback_counts(self):
        return {
            object_id: dict(sorted(counts.items()))
            for object_id, counts in sorted(
                self.progress.get("callback_counts", {}).items())
        }

    def build_report(self):
        self._refresh_blocked_descriptions()
        object_records = []
        for object_id, resource in sorted(
                self.resources.items(),
                key=lambda item: item[1].manifest_order):
            object_records.append(self._report_object(resource))
        removed_records = sorted(
            self.tombstones.values(),
            key=lambda item: (item.get("manifest_order", 0),
                              item.get("removal_index", 0)))
        object_records.extend(self._report_object(record)
                              for record in removed_records)
        objects = sorted(
            object_records,
            key=lambda item: (item.get("manifest_order", 0),
                              item.get("removal_index")
                              if item.get("removal_index") is not None
                              else -1))

        blocked = []
        for resource in sorted(
                self.resources.values(),
                key=lambda item: item.manifest_order):
            if resource.state != STATE_BLOCKED:
                continue
            blocked.append({
                "object_id": resource.object_id,
                "remaining_finalizers": list(resource.finalizers),
                "blocking_dependencies": list(
                    resource.blocking_dependencies),
                "dependency_chains": [list(chain)
                                      for chain in resource.dependency_chains],
                "reason": resource.blocking_reason,
            })

        removal_index = {
            object_id: index
            for index, object_id in enumerate(self.removal_order)
        }
        reverse_dependency_valid = True
        violations = []
        definitions = {}
        for record in objects:
            definitions[record.get("object_id", record.get("id"))] = record
        for object_id, record in definitions.items():
            if object_id not in removal_index:
                continue
            for dependency in record.get("dependencies", []):
                if dependency not in removal_index:
                    continue
                if removal_index[object_id] > removal_index[dependency]:
                    reverse_dependency_valid = False
                    violations.append({
                        "object_id": object_id,
                        "dependency": dependency,
                        "object_removal_index": removal_index[object_id],
                        "dependency_removal_index": removal_index[dependency],
                    })

        summary = {
            "total": len(objects),
            "normal": sum(1 for item in objects
                          if item.get("state") == STATE_NORMAL),
            "pending": sum(1 for item in objects
                           if item.get("state") == STATE_PENDING),
            "blocked": sum(1 for item in objects
                           if item.get("state") == STATE_BLOCKED),
            "removed": sum(1 for item in objects
                           if item.get("state") == STATE_REMOVED),
            "callback_total": self._callback_total(),
            "removal_count": len(self.removal_order),
            "conflict_count": len(self.conflicts),
        }
        return {
            "schema": "rescue-kernel-report/v1",
            "status": self.status,
            "scan_mode": self.scan_mode,
            "manifest_signature": self.manifest_signature,
            "summary": summary,
            "objects": objects,
            "removal_order": list(self.removal_order),
            "removal_order_reverse_dependency_valid":
                reverse_dependency_valid,
            "removal_order_violations": violations,
            "blocked": blocked,
            "conflicts": list(self.conflicts),
            "errors": self._sorted_diagnostics(),
            "callback_counts": self._per_object_callback_counts(),
            "completion_trace": list(
                self.progress.get("completion_trace", [])),
            "version_conflicts": dict(
                self.progress.get("version_conflicts", {})),
            "advance_metrics": dict(
                self.progress.get("advance_metrics", {})),
            "benchmark": self.benchmark,
        }

    def write_report(self):
        if not self.write_outputs:
            return None
        report = self.build_report()
        _atomic_json(self.state_dir / "report.json", report)
        return report

    # ------------------------------------------------------------------
    # Main run

    def _prepare(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        if self.reset:
            self._remove_previous_outputs()
        valid = self._build_resources()
        if not valid:
            self.status = "INVALID"
            self._save_state()
            self.write_report()
            return False
        loaded = self._load_state()
        if not loaded:
            self.resources = {
                object_id: resource
                for object_id, resource in self.resources.items()
            }
            self.progress = self._base_progress()
            self.progress["manifest_signature"] = self.manifest_signature
            self.status = "RUNNING"
            self._save_state()
        elif self.status in (STATE_NORMAL, "NEW"):
            self.status = "RUNNING"
        return True

    def run(self):
        try:
            if not self._prepare():
                return {
                    "status": self.status,
                    "exit_code": 2,
                    "report": self.build_report(),
                }
            if not self._load_events():
                self.status = "INVALID"
                self._save_state()
                report = self.write_report()
                return {
                    "status": self.status,
                    "exit_code": 2,
                    "report": report,
                }

            self.status = "RUNNING"
            index = 0
            while index < len(self.events):
                bucket = [self.events[index]]
                key = self.events[index]["time_key"]
                index += 1
                while index < len(self.events) and \
                        self.events[index]["time_key"] == key:
                    bucket.append(self.events[index])
                    index += 1
                self._process_bucket(bucket)
                self._save_state()

            self.status = "COMPLETE"
            self._refresh_blocked_descriptions()
            self._save_state()
            report = self.write_report()
            failure_path = self.state_dir / "failure.json"
            if failure_path.exists():
                failure_path.unlink()
            return {
                "status": self.status,
                "exit_code": 0,
                "report": report,
            }
        except InjectedFailure as failure:
            self.failure = {
                "type": "INJECTED_FAILURE",
                "object_id": failure.object_id,
                "finalizer": failure.finalizer,
                "reason": failure.reason,
                "status": "INTERRUPTED",
            }
            self.status = "INTERRUPTED"
            self._save_state()
            if self.write_outputs:
                _atomic_json(self.state_dir / "failure.json", self.failure)
            report = self.write_report()
            return {
                "status": self.status,
                "exit_code": 75,
                "failure": self.failure,
                "report": report,
            }
        except CallbackFailure as failure:
            self.failure = {
                "type": "CALLBACK_FAILURE",
                "object_id": failure.object_id,
                "finalizer": failure.finalizer,
                "reason": str(failure),
                "status": "INTERRUPTED",
            }
            self.status = "INTERRUPTED"
            self._save_state()
            if self.write_outputs:
                _atomic_json(self.state_dir / "failure.json", self.failure)
            report = self.write_report()
            return {
                "status": self.status,
                "exit_code": 75,
                "failure": self.failure,
                "report": report,
            }

    # ------------------------------------------------------------------
    # Reference comparison used by the scale benchmark

    def compare_with_full_reference(self, reference_state_dir=None):
        if reference_state_dir is None:
            reference_state_dir = self.state_dir / "full-reference"
        reference = KernelEngine(
            resources_dir=self.resources_dir,
            events_path=self.events_path,
            state_dir=reference_state_dir,
            reset=True,
            scan_mode="full",
            callback=None,
            write_outputs=False,
            checkpoint=False,
        )
        reference_result = reference.run()
        if reference_result["status"] not in ("COMPLETE",):
            return {
                "all_equal": False,
                "reference_status": reference_result["status"],
                "error": "full reference did not complete",
            }

        incremental_counts = self._per_object_callback_counts()
        full_counts = reference._per_object_callback_counts()
        incremental_states = self._object_state_map()
        full_states = reference._object_state_map()
        incremental_removal = list(self.removal_order)
        full_removal = list(reference.removal_order)
        incremental_trace = [
            (item.get("object_id"), item.get("finalizer"))
            for item in self.progress.get("completion_trace", [])
        ]
        full_trace = [
            (item.get("object_id"), item.get("finalizer"))
            for item in reference.progress.get("completion_trace", [])
        ]
        result = {
            "all_equal": (
                incremental_counts == full_counts and
                incremental_states == full_states and
                incremental_removal == full_removal and
                incremental_trace == full_trace
            ),
            "incremental": {
                "callback_total": self._callback_total(),
                "per_object_callback_counts": incremental_counts,
                "states": incremental_states,
                "removal_order": incremental_removal,
                "completion_trace": incremental_trace,
            },
            "full_reference": {
                "callback_total": reference._callback_total(),
                "per_object_callback_counts": full_counts,
                "states": full_states,
                "removal_order": full_removal,
                "completion_trace": full_trace,
            },
            "callback_total_equal": (
                self._callback_total() == reference._callback_total()),
            "per_object_callback_counts_equal":
                incremental_counts == full_counts,
            "states_equal": incremental_states == full_states,
            "removal_order_equal": incremental_removal == full_removal,
            "completion_trace_equal": incremental_trace == full_trace,
        }
        self.benchmark = result
        if self.write_outputs:
            _atomic_json(self.state_dir / "benchmark.json", result)
            self.write_report()
        return result


def run_kernel(resources_dir="resources", events_path="events.json",
               state_dir="state", **kwargs):
    engine = KernelEngine(
        resources_dir=resources_dir,
        events_path=events_path,
        state_dir=state_dir,
        **kwargs)
    return engine.run()

