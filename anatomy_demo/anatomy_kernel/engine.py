"""Interactive session engine: operation dispatch, local recompute, verify."""

import json
from dataclasses import dataclass
from typing import Any

from .clipping import evaluate_clip
from .errors import KernelError, OpError, SnapshotError
from .model import Hierarchy
from .occlusion import (
    PairRecord,
    compute_all_pairs,
    evaluate_pair,
    pair_key,
)
from .snapshot import Snapshot, SnapshotStore
from .state import OrgState, compute_states
from .suggestions import build_suggestions

VALID_OPS = {
    "select",
    "show",
    "hide",
    "opacity",
    "clip",
    "clip_off",
    "rollback",
    "snapshots",
    "help",
}


def help_text() -> str:
    return (
        "支持的逐行操作（JSONL 或空格文本）：\n"
        "  select <器官编号>                 选中器官\n"
        "  show <器官编号> / hide <器官编号>  显示/隐藏器官（后代按继承传播）\n"
        "  opacity <器官编号> <0..1>         设置自身透明度（后代乘法继承）\n"
        "  clip <目标> <nx> <ny> <nz> <offset> 启用剖切，平面方程 n·p=offset\n"
        "  clip-off                           关闭剖切\n"
        "  rollback <版本号>                  回到已提交快照版本\n"
        "  snapshots / help / quit            版本清单 / 帮助 / 退出\n"
        "JSON 形式示例: "
        '{"op":"clip","target":"O05","normal":[0,1,0],"offset":1.2}'
    )


def parse_operation_line(line: str) -> dict[str, Any]:
    """Parse one stdin line into an operation dict (JSONL or friendly text)."""
    stripped = line.strip()
    if not stripped:
        return {}
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise OpError(f"操作行不是合法 JSON: {exc.msg}") from exc
        if not isinstance(data, dict):
            raise OpError("JSON 操作必须是对象")
        return data

    tokens = stripped.replace(",", " ").split()
    command = tokens[0].lower()
    if command in ("help", "?"):
        return {"op": "help"}
    if command == "snapshots":
        return {"op": "snapshots"}
    if command in ("quit", "exit"):
        return {"op": "quit"}
    if command == "select":
        if len(tokens) != 2:
            raise OpError("文本语法: select <器官编号>")
        return {"op": "select", "id": tokens[1]}
    if command in ("show", "hide"):
        if len(tokens) != 2:
            raise OpError(f"文本语法: {command} <器官编号>")
        return {"op": command, "id": tokens[1]}
    if command == "opacity":
        if len(tokens) != 3:
            raise OpError("文本语法: opacity <器官编号> <0..1>")
        try:
            value = float(tokens[2])
        except ValueError as exc:
            raise OpError(f"透明度不是数值: {tokens[2]}") from exc
        return {"op": "opacity", "id": tokens[1], "value": value}
    if command in ("clip-off", "clip_off"):
        return {"op": "clip_off"}
    if command == "clip":
        if len(tokens) != 6:
            raise OpError(
                "文本语法: clip <目标器官> <nx> <ny> <nz> <offset>"
            )
        try:
            normal = [float(tokens[2]), float(tokens[3]), float(tokens[4])]
            offset = float(tokens[5])
        except ValueError as exc:
            raise OpError("剖切平面参数必须是数值") from exc
        return {
            "op": "clip",
            "target": tokens[1],
            "normal": normal,
            "offset": offset,
        }
    if command == "rollback":
        if len(tokens) != 2:
            raise OpError("文本语法: rollback <版本号>")
        try:
            version = int(tokens[1])
        except ValueError as exc:
            raise OpError(f"回退版本必须是整数: {tokens[1]}") from exc
        return {"op": "rollback", "version": version}
    raise OpError(f"未知操作码: {tokens[0]}")


@dataclass
class RecomputeCheck:
    affected_organs: list[str]
    affected_pairs: list[str]
    match: bool
    state_diffs: list[dict[str, Any]]
    pair_diffs: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "affected_organs": self.affected_organs,
            "affected_pairs": self.affected_pairs,
            "match": self.match,
            "state_diffs": self.state_diffs,
            "pair_diffs": self.pair_diffs,
        }


class Session:
    def __init__(
        self,
        hier: Hierarchy,
        snapshot_dir: str | None = None,
        initial_snapshot: Snapshot | None = None,
    ):
        self.hier = hier
        self.store = SnapshotStore(snapshot_dir)
        self.records: list[dict[str, Any]] = []
        self.errors: list[dict[str, Any]] = []
        self.selection: str | None = None
        self.clip_config: dict[str, Any] | None = None
        self.version = 0

        if initial_snapshot is not None:
            self._restore_from_snapshot(initial_snapshot, register=True)
        else:
            self.own_visible = {
                oid: organ.default_visible for oid, organ in hier.organs.items()
            }
            self.own_opacity = {
                oid: organ.default_opacity for oid, organ in hier.organs.items()
            }
            self._refresh_full()
            self._save_snapshot(0, label="baseline")

    # ------------------------------------------------------------------ state
    def _refresh_full(self) -> None:
        self.states: dict[str, OrgState] = compute_states(
            self.hier, self.own_visible, self.own_opacity
        )
        self.clip_result = (
            evaluate_clip(
                self.hier,
                self.clip_config["target"],
                (tuple(self.clip_config["normal"]), self.clip_config["offset"]),
                self.states,
            )
            if self.clip_config
            else None
        )
        all_pairs = compute_all_pairs(self.hier, self.states, self.clip_result)
        self.pair_cache: dict[str, PairRecord] = {p.key: p for p in all_pairs}
        self.pairs = all_pairs

    def _snapshot_from_current(self, version: int, label: str) -> Snapshot:
        return Snapshot(
            version=version,
            hierarchy_version=self.hier.hierarchy_version,
            seed=self.hier.seed,
            selection=self.selection,
            own_visible=dict(self.own_visible),
            own_opacity=dict(self.own_opacity),
            clip=dict(self.clip_config) if self.clip_config else None,
            label=label,
        )

    def _save_snapshot(self, version: int, label: str) -> Snapshot:
        snapshot = self._snapshot_from_current(version, label)
        self.store.save(snapshot)
        return snapshot

    def _restore_from_snapshot(self, snapshot: Snapshot, register: bool = False) -> None:
        self.own_visible = {
            oid: snapshot.own_visible.get(oid, organ.default_visible)
            for oid, organ in self.hier.organs.items()
        }
        self.own_opacity = {
            oid: snapshot.own_opacity.get(oid, organ.default_opacity)
            for oid, organ in self.hier.organs.items()
        }
        self.selection = snapshot.selection
        self.clip_config = dict(snapshot.clip) if snapshot.clip else None
        self.version = snapshot.version
        self._refresh_full()
        if register:
            self.store.save(snapshot)

    def rollback_to(self, version: int) -> Snapshot:
        snapshot = self.store.get(version)
        if snapshot is None:
            raise OpError(
                f"回退版本不存在: v{version}（可用版本 {self.store.versions()}）",
                node="rollback",
                details={"requested_version": version, "available": self.store.versions()},
            )
        if snapshot.hierarchy_version != self.hier.hierarchy_version:
            raise SnapshotError(
                "回退快照的层级定义版本与当前输入不符，拒绝加载",
                node="hierarchy_version",
                details={
                    "snapshot_hierarchy_version": snapshot.hierarchy_version,
                    "current_hierarchy_version": self.hier.hierarchy_version,
                },
            )
        self.store.truncate_after(version)
        self._restore_from_snapshot(snapshot)
        return snapshot

    # ------------------------------------------------------------- validation
    def _require_organ(self, organ_id: Any, op_code: str) -> str:
        if not isinstance(organ_id, str) or not organ_id.strip():
            raise OpError(f"操作 {op_code} 缺少器官编号", node=str(organ_id))
        organ_id = organ_id.strip()
        if organ_id not in self.hier.organs:
            raise OpError(
                f"操作 {op_code} 引用了不存在的器官编号: {organ_id}",
                node=organ_id,
                details={"known_ids": self.hier.order},
            )
        return organ_id

    def _validate_clip(self, op: dict[str, Any]) -> dict[str, Any]:
        target = self._require_organ(op.get("target") or op.get("id"), "clip")
        plane_data = op.get("plane")
        if isinstance(plane_data, dict):
            normal_raw = plane_data.get("normal")
            offset_raw = plane_data.get("offset", plane_data.get("d", 0.0))
        else:
            normal_raw = op.get("normal")
            offset_raw = op.get("offset", op.get("d"))
        if not isinstance(normal_raw, (list, tuple)) or len(normal_raw) != 3:
            raise OpError("剖切平面需要 3 分量 normal", node=target)
        try:
            normal = [float(v) for v in normal_raw]
            offset = float(offset_raw)
        except (TypeError, ValueError) as exc:
            raise OpError("剖切平面参数必须是数值", node=target) from exc
        if all(abs(v) < 1e-12 for v in normal):
            raise OpError("剖切平面法向量不能为零向量", node=target)
        if not all(map(lambda v: v == v and abs(v) != float("inf"), normal + [offset])):
            raise OpError("剖切平面参数包含 NaN/无穷值", node=target)
        return {"target": target, "normal": normal, "offset": offset}

    # ------------------------------------------------------------ recompute
    def _verify_against_full(self) -> RecomputeCheck:
        full_states = compute_states(self.hier, self.own_visible, self.own_opacity)
        full_clip = (
            evaluate_clip(
                self.hier,
                self.clip_config["target"],
                (tuple(self.clip_config["normal"]), self.clip_config["offset"]),
                full_states,
            )
            if self.clip_config
            else None
        )
        full_pairs = compute_all_pairs(self.hier, full_states, full_clip)
        full_by_key = {p.key: p for p in full_pairs}

        state_diffs: list[dict[str, Any]] = []
        for oid in self.hier.order:
            current = self.states[oid]
            expected = full_states[oid]
            fields = ("own_visible", "visible", "hidden_by", "hide_reason")
            for field_name in fields:
                if getattr(current, field_name) != getattr(expected, field_name):
                    state_diffs.append(
                        {
                            "organ": oid,
                            "field": field_name,
                            "local": getattr(current, field_name),
                            "full": getattr(expected, field_name),
                        }
                    )
            if current.blocking_path != expected.blocking_path:
                state_diffs.append(
                    {
                        "organ": oid,
                        "field": "blocking_path",
                        "local": current.blocking_path,
                        "full": expected.blocking_path,
                    }
                )
            if abs(current.opacity_effective - expected.opacity_effective) > 1e-10:
                state_diffs.append(
                    {
                        "organ": oid,
                        "field": "opacity_effective",
                        "local": current.opacity_effective,
                        "full": expected.opacity_effective,
                    }
                )

        pair_diffs: list[dict[str, Any]] = []
        local_keys = set(self.pair_cache)
        full_keys = set(full_by_key)
        for key in sorted(local_keys - full_keys):
            pair_diffs.append({"pair": key, "field": "missing_in_full", "local": True})
        for key in sorted(full_keys - local_keys):
            pair_diffs.append({"pair": key, "field": "missing_in_local", "full": True})
        for key in sorted(local_keys & full_keys):
            local_record = self.pair_cache[key]
            full_record = full_by_key[key]
            for field_name in ("occluder", "target", "blocked", "sampled", "conflict"):
                if getattr(local_record, field_name) != getattr(full_record, field_name):
                    pair_diffs.append(
                        {
                            "pair": key,
                            "field": field_name,
                            "local": getattr(local_record, field_name),
                            "full": getattr(full_record, field_name),
                        }
                    )
            if abs(local_record.ratio - full_record.ratio) > 1e-10:
                pair_diffs.append(
                    {
                        "pair": key,
                        "field": "ratio",
                        "local": local_record.ratio,
                        "full": full_record.ratio,
                    }
                )
        return RecomputeCheck(
            affected_organs=[],
            affected_pairs=[],
            match=not state_diffs and not pair_diffs,
            state_diffs=state_diffs,
            pair_diffs=pair_diffs,
        )

    def _local_recompute(
        self,
        kind: str,
        target_id: str | None = None,
        clip_target: str | None = None,
        extra_endpoints: set[str] | None = None,
        full_reset: bool = False,
    ) -> RecomputeCheck:
        if full_reset:
            self._refresh_full()
            check = self._verify_against_full()
            check.affected_organs = list(self.hier.order)
            check.affected_pairs = sorted(self.pair_cache.keys())
            return check

        affected_organs: list[str] = []
        affected_keys: set[str] = set()
        subtree: set[str] = set()

        if kind in ("show", "hide", "opacity") and target_id is not None:
            affected_organs = self.hier.subtree(target_id)
            subtree = set(affected_organs)
            recomputed_states = compute_states(
                self.hier, self.own_visible, self.own_opacity
            )
            for oid in affected_organs:
                self.states[oid] = recomputed_states[oid]
        elif kind == "clip" and clip_target is not None:
            affected_organs = self.hier.subtree(clip_target)
            subtree = set(affected_organs)
            recomputed_states = compute_states(
                self.hier, self.own_visible, self.own_opacity
            )
            for oid in affected_organs:
                self.states[oid] = recomputed_states[oid]

        # Clip judgement is a single-organ evaluation; always refresh it so
        # ancestor visibility changes are reflected in the miss reason.
        if self.clip_config is not None:
            self.clip_result = evaluate_clip(
                self.hier,
                self.clip_config["target"],
                (tuple(self.clip_config["normal"]), self.clip_config["offset"]),
                self.states,
            )

        candidate_endpoints: set[str] = set(subtree)
        if clip_target is not None:
            candidate_endpoints.add(clip_target)
        if extra_endpoints:
            candidate_endpoints.update(extra_endpoints)
        for key in list(self.pair_cache.keys()):
            endpoint_a, endpoint_b = key.split("|")
            if endpoint_a in candidate_endpoints or endpoint_b in candidate_endpoints:
                affected_keys.add(key)

        visible_now = {oid for oid in self.hier.order if self.states[oid].visible}
        for index, id_a in enumerate(self.hier.order):
            if id_a not in visible_now:
                continue
            for id_b in self.hier.order[index + 1 :]:
                if id_b not in visible_now:
                    continue
                key = pair_key(id_a, id_b)
                if key in affected_keys or (
                    (id_a in candidate_endpoints or id_b in candidate_endpoints)
                    and key not in self.pair_cache
                ):
                    affected_keys.add(key)

        for key in sorted(affected_keys):
            id_a, id_b = key.split("|")
            if id_a not in visible_now or id_b not in visible_now:
                self.pair_cache.pop(key, None)
                continue
            record = evaluate_pair(
                self.hier,
                self.states[id_a],
                self.states[id_b],
                self.clip_result,
                self.hier.sample_step,
                self.hier.conflict_threshold,
            )
            if record is None:
                self.pair_cache.pop(key, None)
            else:
                self.pair_cache[key] = record

        self.pairs = sorted(
            self.pair_cache.values(), key=lambda p: (-p.depth_occluder, -p.ratio, p.key)
        )
        check = self._verify_against_full()
        check.affected_organs = affected_organs
        check.affected_pairs = sorted(affected_keys)
        return check

    # -------------------------------------------------------------- dispatch
    def handle_line(self, line: str) -> dict[str, Any]:
        try:
            op = parse_operation_line(line)
        except OpError as exc:
            return self._record_error(line, exc, op_code=None)
        if not op:
            return {}
        return self.dispatch(op, raw_line=line)

    def dispatch(self, op: dict[str, Any], raw_line: str = "") -> dict[str, Any]:
        op_code = str(op.get("op", "")).strip().lower()
        if op_code not in VALID_OPS:
            return self._record_error(
                raw_line or json.dumps(op, ensure_ascii=False),
                OpError(f"未知操作码: {op.get('op')!r}", details={"op": op.get("op")}),
                op_code=op_code or "unknown",
            )
        try:
            if op_code == "help":
                return self._record_info(raw_line, op_code, help_text())
            if op_code == "snapshots":
                return self._record_info(
                    raw_line,
                    op_code,
                    {"versions": self.store.versions(), "current": self.version},
                )
            if op_code == "quit":
                return self._record_info(raw_line, op_code, {"quit": True})

            if op_code == "select":
                organ_id = self._require_organ(op.get("id"), op_code)
                self.selection = organ_id
                check = self._local_recompute("select")
                self.version += 1
                self._save_snapshot(self.version, label=f"select:{organ_id}")
                return self._record_success(raw_line, op_code, check)

            if op_code in ("show", "hide"):
                organ_id = self._require_organ(op.get("id"), op_code)
                self.own_visible[organ_id] = op_code == "show"
                check = self._local_recompute(op_code, target_id=organ_id)
                self.version += 1
                self._save_snapshot(
                    self.version, label=f"{op_code}:{organ_id}"
                )
                return self._record_success(raw_line, op_code, check)

            if op_code == "opacity":
                organ_id = self._require_organ(op.get("id"), op_code)
                value = op.get("value", op.get("opacity"))
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise OpError(
                        f"透明度必须是 0..1 的数值，收到: {value!r}", node=organ_id
                    )
                value = float(value)
                if not (0.0 <= value <= 1.0):
                    raise OpError(
                        f"透明度越界: {value}（允许区间 [0,1]）", node=organ_id
                    )
                self.own_opacity[organ_id] = value
                check = self._local_recompute("opacity", target_id=organ_id)
                self.version += 1
                self._save_snapshot(
                    self.version, label=f"opacity:{organ_id}={value}"
                )
                return self._record_success(raw_line, op_code, check)

            if op_code == "clip":
                clip = self._validate_clip(op)
                previous_clip_target = (
                    self.clip_config["target"] if self.clip_config else None
                )
                self.clip_config = clip
                check = self._local_recompute(
                    "clip",
                    clip_target=clip["target"],
                    extra_endpoints={previous_clip_target}
                    if previous_clip_target
                    and previous_clip_target != clip["target"]
                    else None,
                )
                self.version += 1
                self._save_snapshot(
                    self.version,
                    label=f"clip:{clip['target']}@{clip['offset']}",
                )
                return self._record_success(raw_line, op_code, check)

            if op_code == "clip_off":
                self.clip_config = None
                self._refresh_full()
                check = self._verify_against_full()
                check.affected_organs = []
                check.affected_pairs = sorted(self.pair_cache.keys())
                self.version += 1
                self._save_snapshot(self.version, label="clip_off")
                return self._record_success(raw_line, op_code, check)

            if op_code == "rollback":
                version = op.get("version")
                if isinstance(version, bool) or not isinstance(version, int):
                    try:
                        version = int(version)
                    except (TypeError, ValueError) as exc:
                        raise OpError(
                            f"rollback 版本号必须是整数，收到: {version!r}"
                        ) from exc
                snapshot = self.rollback_to(version)
                check = RecomputeCheck(
                    affected_organs=list(self.hier.order),
                    affected_pairs=sorted(self.pair_cache.keys()),
                    match=True,
                    state_diffs=[],
                    pair_diffs=[],
                )
                record = self._record_success(
                    raw_line, op_code, check, extra={"rollback_to": version}
                )
                record["snapshot_label"] = snapshot.label
                return record
        except KernelError as exc:
            return self._record_error(
                raw_line or json.dumps(op, ensure_ascii=False), exc, op_code=op_code
            )

    # -------------------------------------------------------------- records
    def _current_suggestions(self) -> list[dict[str, Any]]:
        return build_suggestions(
            self.hier, self.states, self.clip_result, self.pairs
        )

    def _base_record(
        self,
        raw_line: str,
        op_code: str,
        ok: bool,
        error: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "version": self.version,
            "line": raw_line,
            "op": op_code,
            "ok": ok,
            "error": error,
            "selection": self.selection,
            "states": [self.states[oid].to_report() for oid in self.hier.order]
            if hasattr(self, "states")
            else [],
            "clip": self.clip_result,
            "pairs": [p.to_report() for p in self.pairs]
            if hasattr(self, "pairs")
            else [],
            "conflicts": [
                p.to_report() for p in getattr(self, "pairs", []) if p.conflict
            ],
            "suggestions": self._current_suggestions() if hasattr(self, "states") else [],
            "recompute": None,
        }

    def _record_success(
        self,
        raw_line: str,
        op_code: str,
        check: RecomputeCheck,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        record = self._base_record(raw_line, op_code, True)
        record["recompute"] = check.to_dict()
        if extra:
            record.update(extra)
        self.records.append(record)
        return record

    def _record_info(self, raw_line: str, op_code: str, payload: Any) -> dict[str, Any]:
        record = self._base_record(raw_line, op_code, True)
        record["info"] = payload
        record["recompute"] = None
        self.records.append(record)
        return record

    def _record_error(
        self, raw_line: str, exc: Exception, op_code: str | None = None
    ) -> dict[str, Any]:
        if isinstance(exc, KernelError):
            error_dict = exc.to_dict()
        else:
            error_dict = {
                "code": "E_OP",
                "message": str(exc),
                "node": None,
                "details": {},
            }
        record = self._base_record(
            raw_line, op_code or "error", False, error=error_dict
        )
        record["rejected"] = True
        record["state_unchanged"] = True
        self.errors.append(
            {"line": raw_line, "version": self.version, "error": error_dict}
        )
        self.records.append(record)
        return record

    def run_lines(self, lines: list[str]) -> list[dict[str, Any]]:
        for line in lines:
            record = self.handle_line(line)
            if record and record.get("op") == "quit":
                break
        return self.records
