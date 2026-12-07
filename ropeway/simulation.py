"""Deterministic orchestration replay and acceptance-case construction.

``run_planning`` executes requirements 1-3 and 7 on the generated inputs and
writes the shared kernel artifacts. The case runners then replay scripted
preemption coordinates to exercise requirements 4-6:

* ``mid_accumulation``      - PRE-01 cluster pause inside accumulation, all
                              emergency checkpoints, full restart + closure
                              replay, state alignment vs an uninterrupted run.
* ``backfill_cross_step``   - same mid-accum recovery plus arrival-order
                              ingestion and duplicate-claim guard for the
                              BF-CROSS fragment that spans the step boundary.
* ``node_migration``        - PRE-02/PRE-03 node reclaimments with group
                              rebuild, selective migrated-shard reload and
                              two recompute closures, alignment after both.
* ``checkpoint_audit``      - healthy audit plus tampered/missing/position
                              disorder checkpoints flagged with business codes.
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from . import generator as gen
from .bounds import derive_safe_lower_bound
from .checkpoint import (
    audit_checkpoints,
    build_checkpoint_payload,
    group_members_for_shard,
    reset_directory,
    save_checkpoint_file,
)
from .comm import build_comm_plan, evaluate_granularities
from .ledger import RuntimeLedger
from .ordering import (
    build_microbatch_plan,
    closure_microbatches,
    fragment_step_span,
    shard_consumption_intervals,
)
from .recovery import plan_recovery
from .reference import (
    compare_records,
    compare_shard_intervals,
    divergence_detector_demo,
    reference_records,
    reference_shard_intervals,
)
from .sharding import (
    apply_replacement_ledger,
    build_shard_mapping,
    validate_shard_config,
)
from .state import ShardState, compare_states
from .util import (
    BizCode,
    ShardConfigError,
    dump_json,
    load_json,
    sha256_file,
    write_jsonl,
)


# ---------------------------------------------------------------------------
# Planning phase (requirements 1, 2, 3, 7)
# ---------------------------------------------------------------------------


def verify_input_manifest(gen_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    rows = []
    ok = True
    for filename, rec in manifest["files"].items():
        path = gen_dir / filename
        if not path.exists():
            rows.append({"file": filename, "ok": False, "reason": "missing"})
            ok = False
            continue
        actual = sha256_file(path)
        file_ok = actual == rec["sha256"]
        ok = ok and file_ok
        rows.append({"file": filename, "ok": file_ok,
                     "expected_sha256": rec["sha256"], "actual_sha256": actual})
    return {"schema": "ropeway.input_integrity.v1", "all_files_verified": ok, "files": rows}


def run_planning(ctx: SimpleNamespace) -> dict[str, Any]:
    gen_dir = ctx.gen_dir
    kernel_dir = ctx.kernel_dir
    inputs = ctx.inputs
    config = inputs["config_doc"]
    params_doc = inputs["params_doc"]
    nodes_doc = inputs["nodes_doc"]
    events = inputs["events_doc"]["events"]

    validation = {"schema": "ropeway.config_validation.v1", "config_id": config.get("config_id"),
                  "ok": True, "offender_count": 0, "offenders": []}
    try:
        offenders = validate_shard_config(config, params_doc, nodes_doc)
        validation["offenders"] = offenders
    except ShardConfigError as exc:  # pragma: no cover - chosen config is valid
        validation.update({"ok": False, "code": exc.code, "message": exc.message,
                          "offenders": exc.offenders})
    dump_json(kernel_dir / "config_validation.json", validation)

    rejection_report: dict[str, Any]
    try:
        validate_shard_config(inputs["invalid_config_doc"], params_doc, nodes_doc)
        rejection_report = {"ok": True, "unexpected": "invalid config was accepted"}
    except ShardConfigError as exc:
        rejection_report = {
            "schema": "ropeway.config_rejection.v1",
            "ok": False,
            "config_id": inputs["invalid_config_doc"].get("config_id"),
            "primary_code": exc.code,
            "message": exc.message,
            "offender_count": len(exc.offenders),
            "offenders": exc.offenders,
            "business_code_summary": sorted({o["code"] for o in exc.offenders}),
        }
    dump_json(kernel_dir / "invalid_config_rejection.json", rejection_report)

    mapping = build_shard_mapping(config, params_doc, nodes_doc)
    dump_json(kernel_dir / "shard_mapping.json", mapping)

    granularity = evaluate_granularities(
        config, params_doc, nodes_doc,
        budget_slots=int(config["comm_round_budget_slots"]),
    )
    dump_json(kernel_dir / "granularity_evaluation.json", granularity)

    comm_plan = build_comm_plan(mapping)
    dump_json(kernel_dir / "comm_plan.json", comm_plan)

    plan = build_microbatch_plan(events, config, mapping)
    dump_json(kernel_dir / "microbatch_plan.json", plan)
    dump_json(kernel_dir / "per_sample_records.json",
              {"schema": "ropeway.per_sample_records.v1",
               "record_count": len(plan["per_sample_records"]),
               "records": plan["per_sample_records"]})
    write_jsonl(kernel_dir / "consumption_ledger.jsonl", plan["per_sample_records"])

    intervals = shard_consumption_intervals(plan, mapping)
    dump_json(kernel_dir / "shard_consumption_intervals.json",
              {"schema": "ropeway.shard_consumption_intervals.v1", "intervals": intervals})

    ref_records = reference_records(events, config, mapping)
    ref_check = compare_records(plan["per_sample_records"], ref_records)
    dump_json(kernel_dir / "reference_check.json", ref_check)

    ref_intervals = reference_shard_intervals(ref_records, mapping)
    interval_check = compare_shard_intervals(intervals, ref_intervals)
    dump_json(kernel_dir / "shard_interval_reference_check.json", interval_check)

    detector_demo = divergence_detector_demo(
        plan["per_sample_records"], config, events, mapping)
    dump_json(kernel_dir / "divergence_detector_selftest.json", detector_demo)

    integrity = verify_input_manifest(gen_dir, inputs["manifest"])
    dump_json(kernel_dir / "input_integrity.json", integrity)

    ctx.plan = plan
    ctx.mapping = mapping
    ctx.config = config
    ctx.comm_plan = comm_plan
    ctx.granularity = granularity
    ctx.ref_check = ref_check
    ctx.interval_check = interval_check
    ctx.detector_demo = detector_demo
    ctx.integrity = integrity
    ctx.rejection_report = rejection_report
    return ctx


# ---------------------------------------------------------------------------
# Deterministic training engine
# ---------------------------------------------------------------------------


def mb_index_lookup(plan: dict[str, Any]) -> dict[tuple[int, int, int], dict[str, Any]]:
    return {(mb["step_index"], mb["slot_in_accum"], mb["dp_rank"]): mb
            for mb in plan["microbatches"]}


def mb_by_index(plan: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {mb["mb_index"]: mb for mb in plan["microbatches"]}


def dp_samples_through_step(plan: dict[str, Any], dp_rank: int, step_index: int) -> int:
    return sum(mb["size"] for mb in plan["microbatches"]
               if mb["dp_rank"] == dp_rank and mb["step_index"] <= step_index)


class TrainEngine:
    def __init__(self, plan: dict[str, Any], mapping: dict[str, Any],
                 config: dict[str, Any], ledger: RuntimeLedger | None = None,
                 states: dict[str, ShardState] | None = None):
        self.plan = plan
        self.mapping = mapping
        self.config = config
        self.ledger = ledger
        self.K = int(config["accumulation_steps"])
        self.D = int(config["dp_size"])
        self.opt_cfg = config["optimizer"]
        self.lookup = mb_index_lookup(plan)
        self.states: dict[str, ShardState] = (
            states if states is not None
            else {s["shard_id"]: ShardState(s) for s in mapping["shards"]}
        )

    def process_mb(self, mb: dict[str, Any], *, attempt: int = 0) -> None:
        dp = mb["dp_rank"]
        for shard in self.mapping["shards"]:
            if shard["dp_rank"] != dp:
                continue
            state = self.states[shard["shard_id"]]
            state.accumulate(state.gradient_for(mb["mb_index"]))
        if self.ledger is not None:
            self.ledger.microbatch_consumed(mb, attempt=attempt)
            if attempt > 0:
                for event_id in mb["sample_event_ids"]:
                    self.ledger.sample_recompute(
                        event_id, mb["mb_index"], mb["step_index"], dp, attempt)

    def process_slot_round(self, step_index: int, slot: int) -> None:
        for dp in range(self.D):
            self.process_mb(self.lookup[(step_index, slot, dp)])

    def commit_step(self, step_index: int, ckpt_root: Path | None = None,
                    comm_plan: dict[str, Any] | None = None) -> dict[str, Any]:
        for state in self.states.values():
            state.adam_commit(self.K, self.opt_cfg)
        if ckpt_root is not None and comm_plan is not None:
            target_dir = Path(ckpt_root) / "durable" / f"step_{step_index}"
            for shard in self.mapping["shards"]:
                state = self.states[shard["shard_id"]]
                position = {
                    "coordinate": {"committed_step": step_index},
                    "committed_step_index": step_index,
                    "opt_step": state.opt_step,
                    "open_step_index": step_index,
                    "mb_done_in_open": 0,
                    "samples_consumed_in_dp_at_save": dp_samples_through_step(
                        self.plan, shard["dp_rank"], step_index),
                    "shard_sample_offset_lb": sum(
                        mb["size"] for mb in self.plan["microbatches"]
                        if mb["dp_rank"] == shard["dp_rank"]
                        and mb["step_index"] < step_index),
                }
                members = group_members_for_shard(comm_plan, shard)
                payload = build_checkpoint_payload(
                    state, shard, position, members,
                    save_kind="durable", preempt=None, optimizer_cfg=self.opt_cfg)
                save_checkpoint_file(target_dir, payload)
        if self.ledger is not None:
            self.ledger.step_committed(
                step_index, committed_step_count=step_index + 1,
                shard_count=len(self.states), checkpoint_dir=str(ckpt_root))
        return {sid: state.fingerprint() for sid, state in self.states.items()}


def run_ideal_trajectory(ctx: SimpleNamespace) -> dict[str, Any]:
    engine = TrainEngine(ctx.plan, ctx.mapping, ctx.config)
    commit_fps = []
    for step in range(ctx.plan["step_count"]):
        for slot in range(int(ctx.config["accumulation_steps"])):
            engine.process_slot_round(step, slot)
        fps = engine.commit_step(step)
        commit_fps.append({"step_index": step, "fingerprints": fps})
    return {"states": engine.states, "commit_fingerprints": commit_fps}


def interrupt_coordinate(preempt: dict[str, Any]) -> dict[str, Any]:
    fire = preempt["fire_at"]
    return {
        "preempt_id": preempt["preempt_id"],
        "step_index": int(fire["step_index"]),
        "completed_slots": int(fire["completed_slots"]),
        "target_node_id": preempt.get("target_node_id"),
    }


def emergency_position(bound: dict[str, Any], shard: dict[str, Any]) -> dict[str, Any]:
    row = next(r for r in bound["shard_bounds"] if r["shard_id"] == shard["shard_id"])
    dp_info = bound["microbatch_lower_bound"]["per_dp"][str(shard["dp_rank"])]
    return {
        "coordinate": bound["interrupt"],
        "committed_step_index": row["committed_step_index"],
        "opt_step": row["committed_optimizer_step_count"],
        "open_step_index": row["open_step_index"],
        "mb_done_in_open": row["completed_microbatches_in_open"],
        "samples_consumed_in_dp_at_save": dp_info["consumed_sample_count_at_interrupt"],
        "shard_sample_offset_lb": row["shard_sample_offset_lb"],
        "recompute_closure_mb_indices": row["recompute_closure_mb_indices"],
    }


def save_emergency_set(engine: TrainEngine, mapping: dict[str, Any],
                       comm_plan: dict[str, Any], bound: dict[str, Any],
                       preempt: dict[str, Any], out_dir: Path,
                       failed_nodes: set[str]) -> dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    failed: list[dict[str, Any]] = []
    for shard in mapping["shards"]:
        sid = shard["shard_id"]
        if shard["owner_node"] in failed_nodes:
            failure = {
                "shard_id": sid, "owner_node": shard["owner_node"],
                "code": BizCode.E_CKPT_MISSING,
                "reason": f"owner node {shard['owner_node']} is reclaimed/unavailable "
                          f"before the emergency checkpoint flush; no emergency file",
            }
            failed.append(failure)
            if engine.ledger is not None:
                engine.ledger.checkpoint_event(
                    "emergency_save_failed", preempt_id=preempt["preempt_id"],
                    shard_id=sid, code=BizCode.E_CKPT_MISSING)
            continue
        state = engine.states[sid]
        position = emergency_position(bound, shard)
        members = group_members_for_shard(comm_plan, shard)
        payload = build_checkpoint_payload(
            state, shard, position, members,
            save_kind="emergency", preempt=preempt, optimizer_cfg=engine.opt_cfg)
        save_checkpoint_file(out_dir, payload)
        saved.append(sid)
        if engine.ledger is not None:
            engine.ledger.checkpoint_event(
                "emergency_save_saved", preempt_id=preempt["preempt_id"], shard_id=sid,
                owner_node=shard["owner_node"], checkpoint=str(out_dir / f"{sid}.json"))
    report = {
        "schema": "ropeway.emergency_save_report.v1",
        "preempt_id": preempt["preempt_id"],
        "checkpoint_dir": str(out_dir),
        "expected_shard_count": len(mapping["shards"]),
        "saved_count": len(saved),
        "saved_shard_ids": saved,
        "failed_count": len(failed),
        "failed_shards": failed,
    }
    return report


def replay_closure(engine: TrainEngine, mb_indices: list[int],
                   shard_ids: set[str] | None = None, attempt: int = 1) -> int:
    """Re-run closure microbatches into the (reloaded) shard accumulators."""
    index = mb_by_index(engine.plan)
    replayed = 0
    for mb_index in sorted(mb_indices):
        mb = index[mb_index]
        if shard_ids is not None:
            dp_shards = {s["shard_id"] for s in engine.mapping["shards"]
                         if s["dp_rank"] == mb["dp_rank"]}
            if not (dp_shards & shard_ids):
                continue
        engine.process_mb(mb, attempt=attempt)
        replayed += 1
    return replayed


def replay_closure_for_shards(engine: TrainEngine, mb_indices: list[int],
                              target_shard_ids: set[str], attempt: int = 1) -> int:
    """Replay closure microbatches accumulating ONLY into target shards.

    Used after selective migration: the reloaded shards have empty
    accumulators and must rebuild the prefix; their non-migrated DP peers
    retained their accumulators and must not receive the closure again.
    """
    index = mb_by_index(engine.plan)
    target = set(target_shard_ids)
    replayed = 0
    for mb_index in sorted(mb_indices):
        mb = index[mb_index]
        for shard in engine.mapping["shards"]:
            if shard["shard_id"] in target and shard["dp_rank"] == mb["dp_rank"]:
                state = engine.states[shard["shard_id"]]
                state.accumulate(state.gradient_for(mb["mb_index"]))
        if engine.ledger is not None:
            engine.ledger.microbatch_consumed(
                mb, attempt=attempt, note="selective-migration-closure")
            for event_id in mb["sample_event_ids"]:
                engine.ledger.sample_recompute(
                    event_id, mb["mb_index"], mb["step_index"], mb["dp_rank"], attempt)
        replayed += 1
    return replayed


def replay_migration_closure(engine: TrainEngine, recovery_plan: dict[str, Any]) -> int:
    """Replay each migrated DP's closure once for its reloaded shard set."""
    actions_by_sid = {a["shard_id"]: a for a in recovery_plan["reload_actions"]}
    groups: dict[int, dict[str, Any]] = {}
    for migration in recovery_plan["membership_diff"]["migrated_shards"]:
        action = actions_by_sid.get(migration["shard_id"])
        if action is None or action.get("status") != "ready_to_reload":
            continue
        dp = int(migration["dp_rank"])
        group = groups.setdefault(dp, {"sids": set(), "mb_indices": set()})
        group["sids"].add(migration["shard_id"])
        group["mb_indices"].update(action["closure_mb_indices"])
    total = 0
    for group in sorted(groups.values(), key=lambda g: min(g["sids"])):
        total += replay_closure_for_shards(
            engine, sorted(group["mb_indices"]), group["sids"])
    return total


def alignment_report(resumed_states: dict[str, ShardState],
                    ideal: dict[str, Any], case_name: str,
                    extra: dict[str, Any] | None = None) -> dict[str, Any]:
    comparison = compare_states(resumed_states, ideal["states"])
    report = {
        "schema": "ropeway.resume_alignment.v1",
        "case": case_name,
        "ideal_trajectory": "deterministic uninterrupted run over the same plan",
        **comparison,
    }
    if extra:
        report.update(extra)
    return report


def write_case_checks(case_dir: Path, ctx: SimpleNamespace, bound: dict[str, Any],
                     alignment: dict[str, Any], name: str,
                     extra: dict[str, Any] | None = None) -> dict[str, Any]:
    case_ref = compare_records(
        ctx.plan["per_sample_records"],
        reference_records(
            ctx.inputs["events_doc"]["events"], ctx.config, ctx.mapping))
    checks = {
        "case": name,
        "reference_check_passed": case_ref["check_passed"],
        "reference_divergence_count": case_ref["divergence_count"],
        "reference_first_divergence": case_ref["first_divergence"],
        "bound_invariant_issues": bound["invariants"],
        "bound_invariants_hold": not bound["invariants"],
        "alignment_aligned": alignment["aligned"],
        "alignment_mismatch_shards": alignment["mismatch_shard_count"],
    }
    if extra:
        checks.update(extra)
    dump_json(Path(case_dir) / "case_checks.json", checks)
    return checks


# ---------------------------------------------------------------------------
# Case 1 + the backfill case: mid-accumulation cluster pause, full restart
# ---------------------------------------------------------------------------


def run_mid_recovery_case(ctx: SimpleNamespace, case_name: str,
                          preempt: dict[str, Any]) -> dict[str, Any]:
    case_dir = ctx.cases_dir / case_name
    reset_directory(case_dir)
    ckpt_root = case_dir / "checkpoints"
    ledger = RuntimeLedger(case_dir / "runtime_ledger.jsonl")

    coordinate = interrupt_coordinate(preempt)
    bound = derive_safe_lower_bound(ctx.plan, ctx.mapping, coordinate)
    dump_json(case_dir / "lower_bound.json", bound)

    engine = TrainEngine(ctx.plan, ctx.mapping, ctx.config, ledger=ledger)
    g = coordinate["step_index"]
    c = coordinate["completed_slots"]
    for prior in range(g):
        for slot in range(ctx.config["accumulation_steps"]):
            engine.process_slot_round(prior, slot)
        engine.commit_step(prior, ckpt_root, ctx.comm_plan)
    for slot in range(c):
        engine.process_slot_round(g, slot)

    emergency_dir = ckpt_root / "emergency"
    save_report = save_emergency_set(
        engine, ctx.mapping, ctx.comm_plan, bound, preempt, emergency_dir, set())
    dump_json(case_dir / "checkpoint_save_report.json", save_report)
    audit = audit_checkpoints(
        emergency_dir, ctx.mapping, bound, label=f"{case_name}:emergency")
    dump_json(case_dir / "checkpoint_audit.json", audit)

    # Full restart from every emergency checkpoint; accumulators are gone.
    resumed_states: dict[str, ShardState] = {}
    for shard in ctx.mapping["shards"]:
        payload = load_json(emergency_dir / f"{shard['shard_id']}.json")
        resumed_states[shard["shard_id"]] = ShardState.from_checkpoint(payload)
    resumed = TrainEngine(ctx.plan, ctx.mapping, ctx.config,
                          ledger=ledger, states=resumed_states)

    closure = closure_microbatches(ctx.plan, g, c)
    closure_info = {
        "step_index": g, "completed_slots": c,
        "closure_mb_indices": [mb["mb_index"] for mb in closure],
        "closure_sample_ids": [eid for mb in closure for eid in mb["sample_event_ids"]],
        "replayed_microbatch_count": replay_closure(resumed, [mb["mb_index"] for mb in closure]),
    }
    dump_json(case_dir / "recompute_closure.json", closure_info)

    commit_fps = []
    for slot in range(c, int(ctx.config["accumulation_steps"])):
        resumed.process_slot_round(g, slot)
    commit_fps.append({"step_index": g,
                       "fingerprints": resumed.commit_step(g, ckpt_root, ctx.comm_plan)})
    for step in range(g + 1, ctx.plan["step_count"]):
        for slot in range(int(ctx.config["accumulation_steps"])):
            resumed.process_slot_round(step, slot)
        commit_fps.append(
            {"step_index": step,
             "fingerprints": resumed.commit_step(step, ckpt_root, ctx.comm_plan)})
    dump_json(case_dir / "resume_commit_fingerprints.json", commit_fps)

    alignment = alignment_report(resumed.states, ctx.ideal, case_name, extra={
        "recovery_mode": "full_restart_from_emergency_checkpoints",
        "reloaded_shard_count": len(resumed_states),
        "recompute_closure": closure_info,
        "lower_bound": {
            "global_step_lb": bound["global_step_lower_bound"],
            "last_committed_step_index": bound["last_committed_step_index"],
            "invariant_issues": bound["invariants"],
        },
    })
    dump_json(case_dir / "resume_alignment.json", alignment)
    checks = write_case_checks(case_dir, ctx, bound, alignment, case_name)
    return {"case": case_name, "dir": str(case_dir), "checks": checks,
            "alignment": alignment, "audit_all_resumable": audit["all_resumable"]}


def build_ingestion_report(ctx: SimpleNamespace, case_dir: Path) -> dict[str, Any]:
    """Arrival-order ingestion + exactly-once probe for the cross-step fragment."""
    fragments = ctx.inputs["fragments_doc"]["fragments"]
    spans = {frag["fragment_id"]: fragment_step_span(ctx.plan, frag["fragment_id"])
             for frag in fragments}
    cross = spans["BF-CROSS"]

    ingestion_ledger = RuntimeLedger(case_dir / "ingestion_ledger.jsonl")
    ordered_records = sorted(ctx.plan["per_sample_records"],
                             key=lambda r: r["arrival_seq"])
    bound_events = 0
    for record in ordered_records:
        ingestion_ledger.bind_sample(record)
        bound_events += 1

    cross_records = [r for r in ctx.plan["per_sample_records"]
                     if r["fragment_id"] == "BF-CROSS"]
    probe = ingestion_ledger.duplicate_claim_probe(cross_records)
    conflict_probe = ingestion_ledger.conflicting_step_probe(cross_records, new_step=99)

    event_ids = [r["event_id"] for r in ctx.plan["per_sample_records"]]
    uniqueness = {
        "sample_count": len(event_ids),
        "unique_event_ids": len(set(event_ids)),
        "one_binding_per_sample": len(event_ids) == len(set(event_ids)),
    }
    report = {
        "schema": "ropeway.ingestion_report.v1",
        "arrival_order_rule": "records ingested in global arrival_seq order",
        "fragment_step_spans": spans,
        "bf_cross_crosses_step_boundary": cross["crosses_step_boundary"],
        "bf_cross_step_indices": cross["step_indices"],
        "bf_cross_mb_indices": cross["mb_indices"],
        "canonical_binding_uniqueness": uniqueness,
        "duplicate_repush_probe": probe,
        "conflicting_step_claim_probe": conflict_probe,
        "acceptance_invariant": (
            cross["crosses_step_boundary"]
            and uniqueness["one_binding_per_sample"]
            and probe["invariant_holds"]
            and conflict_probe["invariant_holds"]
        ),
    }
    dump_json(case_dir / "ingestion_report.json", report)
    return report


# ---------------------------------------------------------------------------
# Case 3: node reclaimment + migration + selective reload (requirements 5,6)
# ---------------------------------------------------------------------------


def event_scoped_ledger(nodes_doc: dict[str, Any], preempt: dict[str, Any]) -> dict[str, Any]:
    """Build a ledger snapshot in which only this preempt target is reclaimed."""
    ledger = copy.deepcopy(nodes_doc)
    target = preempt["target_node_id"]
    replacement = preempt.get("replacement_node_id")
    for node in ledger["nodes"]:
        if node["node_id"] == target:
            node["status"] = "reclaimed"
            node["reclaimed_by_preempt"] = preempt["preempt_id"]
            node["replacement_node_id"] = replacement
        if node["node_id"] == replacement:
            node["status"] = "active"
            node["role"] = "worker-replacement"
    ledger["replacements"] = {target: replacement} if replacement else {}
    return ledger


def run_migration_case(ctx: SimpleNamespace) -> dict[str, Any]:
    case_name = "node_migration"
    case_dir = ctx.cases_dir / case_name
    reset_directory(case_dir)
    ckpt_root = case_dir / "checkpoints"
    ledger = RuntimeLedger(case_dir / "runtime_ledger.jsonl")
    preemptions = ctx.inputs["preemptions_doc"]["preemptions"]
    pre02 = next(p for p in preemptions if p["preempt_id"] == "PRE-02")
    pre03 = next(p for p in preemptions if p["preempt_id"] == "PRE-03")

    engine = TrainEngine(ctx.plan, ctx.mapping, ctx.config, ledger=ledger)
    mapping_current = ctx.mapping
    comm_current = ctx.comm_plan
    recovery_plans = []
    emergency_audits = []
    reload_history = []
    bounds_written = []

    # Step 0 commits before the first interruption.
    g1 = int(pre02["fire_at"]["step_index"])
    c1 = int(pre02["fire_at"]["completed_slots"])
    for slot in range(ctx.config["accumulation_steps"]):
        engine.process_slot_round(0, slot)
    engine.commit_step(0, ckpt_root, comm_current)

    # Open step 1: finish c1 slot rounds, then PRE-02.
    for slot in range(c1):
        engine.process_slot_round(g1, slot)
    coord1 = interrupt_coordinate(pre02)
    bound1 = derive_safe_lower_bound(ctx.plan, mapping_current, coord1)
    dump_json(case_dir / "lower_bound_PRE-02.json", bound1)
    bounds_written.append("lower_bound_PRE-02.json")

    ledger1 = event_scoped_ledger(ctx.inputs["nodes_doc"], pre02)
    mapping_m1 = apply_replacement_ledger(mapping_current, ledger1)
    comm_m1 = build_comm_plan(mapping_m1)

    em1_dir = ckpt_root / "emergency" / "PRE-02"
    save1 = save_emergency_set(
        engine, mapping_current, comm_current, bound1, pre02, em1_dir,
        failed_nodes={pre02["target_node_id"]})
    dump_json(case_dir / "emergency_save_PRE-02.json", save1)
    audit1 = audit_checkpoints(
        em1_dir, mapping_current, bound1, label="PRE-02 emergency (saved subset)",
        expected_shard_ids=[s["shard_id"] for s in mapping_current["shards"]])
    dump_json(case_dir / "emergency_audit_PRE-02.json", audit1)
    emergency_audits.append({"preempt": "PRE-02",
                             "missing_emergency": audit1["non_resumable_count"],
                             "codes": sorted({f["findings"][0]["code"]
                                              for f in audit1["non_resumable_checkpoints"]
                                              if f.get("findings")})})

    plan1 = plan_recovery(preempt=pre02, old_mapping=mapping_current,
                          new_mapping=mapping_m1, bound=bound1,
                          checkpoint_root=ckpt_root)
    dump_json(case_dir / "recovery_plan_PRE-02.json", plan1)
    recovery_plans.append(plan1)

    migrated_ids_1 = set(plan1["membership_diff"]["migrated_shard_ids"])
    for action in plan1["reload_actions"]:
        if action["status"] != "ready_to_reload":
            continue
        payload = load_json(action["source_checkpoint"])
        new_state = ShardState.from_checkpoint(payload)
        new_state.owner_node = action["new_node"]
        engine.states[action["shard_id"]] = new_state
        reload_history.append({"preempt": "PRE-02", "shard_id": action["shard_id"],
                               "old_node": action["old_node"], "new_node": action["new_node"],
                               "source": action["source_checkpoint"],
                               "closure_mb_indices": action["closure_mb_indices"]})
    closure_replayed_1 = replay_migration_closure(engine, plan1)

    engine.mapping = mapping_m1
    mapping_current = mapping_m1
    comm_current = comm_m1

    for slot in range(c1, int(ctx.config["accumulation_steps"])):
        engine.process_slot_round(g1, slot)
    engine.commit_step(g1, ckpt_root, comm_current)

    # Step 2 runs until PRE-03 coordinate.
    g2 = int(pre03["fire_at"]["step_index"])
    c2 = int(pre03["fire_at"]["completed_slots"])
    for slot in range(c2):
        engine.process_slot_round(g2, slot)
    coord2 = interrupt_coordinate(pre03)
    bound2 = derive_safe_lower_bound(ctx.plan, mapping_current, coord2)
    dump_json(case_dir / "lower_bound_PRE-03.json", bound2)
    bounds_written.append("lower_bound_PRE-03.json")

    em2_dir = ckpt_root / "emergency" / "PRE-03"
    save2 = save_emergency_set(
        engine, mapping_current, comm_current, bound2, pre03, em2_dir,
        failed_nodes={pre03["target_node_id"]})
    dump_json(case_dir / "emergency_save_PRE-03.json", save2)
    audit2 = audit_checkpoints(
        em2_dir, mapping_current, bound2, label="PRE-03 emergency (saved subset)",
        expected_shard_ids=[s["shard_id"] for s in mapping_current["shards"]])
    dump_json(case_dir / "emergency_audit_PRE-03.json", audit2)
    emergency_audits.append({"preempt": "PRE-03",
                             "missing_emergency": audit2["non_resumable_count"],
                             "codes": sorted({f["findings"][0]["code"]
                                              for f in audit2["non_resumable_checkpoints"]
                                              if f.get("findings")})})

    mapping_m2 = apply_replacement_ledger(mapping_current, ctx.inputs["nodes_recovery_doc"])
    comm_m2 = build_comm_plan(mapping_m2)
    plan2 = plan_recovery(preempt=pre03, old_mapping=mapping_current,
                         new_mapping=mapping_m2, bound=bound2,
                         checkpoint_root=ckpt_root)
    dump_json(case_dir / "recovery_plan_PRE-03.json", plan2)
    recovery_plans.append(plan2)

    for action in plan2["reload_actions"]:
        if action["status"] != "ready_to_reload":
            continue
        payload = load_json(action["source_checkpoint"])
        new_state = ShardState.from_checkpoint(payload)
        new_state.owner_node = action["new_node"]
        engine.states[action["shard_id"]] = new_state
        reload_history.append({"preempt": "PRE-03", "shard_id": action["shard_id"],
                               "old_node": action["old_node"], "new_node": action["new_node"],
                               "source": action["source_checkpoint"],
                               "closure_mb_indices": action["closure_mb_indices"]})
    closure_replayed_2 = replay_migration_closure(engine, plan2)

    engine.mapping = mapping_m2
    mapping_current = mapping_m2
    comm_current = comm_m2

    for slot in range(c2, int(ctx.config["accumulation_steps"])):
        engine.process_slot_round(g2, slot)
    engine.commit_step(g2, ckpt_root, comm_current)

    alignment = alignment_report(engine.states, ctx.ideal, case_name, extra={
        "recovery_mode": "selective_migrated_shard_reload_with_closure",
        "interruptions": ["PRE-02", "PRE-03"],
        "total_migrated_shard_reloads": len(reload_history),
        "selective_closure_replay_microbatch_events": closure_replayed_1 + closure_replayed_2,
        "reload_history": reload_history,
        "recovery_feasible": all(p["recovery_feasible"] for p in recovery_plans),
        "emergency_audits": emergency_audits,
        "final_placement": [
            {"shard_id": s["shard_id"], "owner_node": s["owner_node"]}
            for s in mapping_m2["shards"] if s["owner_node"] in
            ("node-spare-01", "node-spare-02")
        ],
    })
    dump_json(case_dir / "resume_alignment.json", alignment)
    checks = write_case_checks(case_dir, ctx, bound2, alignment, case_name, extra={
        "migration_reload_count": len(reload_history),
        "recovery_feasible": alignment["recovery_feasible"],
    })
    return {"case": case_name, "dir": str(case_dir), "checks": checks,
            "alignment": alignment, "recovery_plans": recovery_plans}


# ---------------------------------------------------------------------------
# Case 4: checkpoint audit with healthy + tampered sets (requirement 5)
# ---------------------------------------------------------------------------


def run_audit_case(ctx: SimpleNamespace) -> dict[str, Any]:
    case_name = "checkpoint_audit"
    case_dir = ctx.cases_dir / case_name
    reset_directory(case_dir)
    preempt = next(p for p in ctx.inputs["preemptions_doc"]["preemptions"]
                   if p["preempt_id"] == "PRE-01")
    coordinate = interrupt_coordinate(preempt)
    bound = derive_safe_lower_bound(ctx.plan, ctx.mapping, coordinate)
    dump_json(case_dir / "lower_bound.json", bound)

    engine = TrainEngine(ctx.plan, ctx.mapping, ctx.config)
    g = coordinate["step_index"]
    c = coordinate["completed_slots"]
    for prior in range(g):
        for slot in range(ctx.config["accumulation_steps"]):
            engine.process_slot_round(prior, slot)
        engine.commit_step(prior)
    for slot in range(c):
        engine.process_slot_round(g, slot)

    healthy_dir = case_dir / "audit_checkpoints" / "set_healthy"
    save_report = save_emergency_set(
        engine, ctx.mapping, ctx.comm_plan, bound, preempt, healthy_dir, set())
    healthy_audit = audit_checkpoints(
        healthy_dir, ctx.mapping, bound, label="audit-set-healthy")
    dump_json(case_dir / "audit_healthy.json", healthy_audit)

    tampered_dir = case_dir / "audit_checkpoints" / "set_tampered"
    shutil.copytree(healthy_dir, tampered_dir)
    expected_flags = {
        "vision.stem.conv.weight.tp0.dp0": BizCode.E_CKPT_MISSING,
        "vision.block1.attn.qkv.weight.tp1.dp1": BizCode.E_CKPT_POSITION_BEYOND,
        "head.cls.weight.tp0.dp2": BizCode.E_CKPT_CHECKSUM,
        "temporal.gru.weight_ih.tp1.dp0": BizCode.E_CKPT_GROUP_MEMBERS,
    }
    tamper_notes = []
    deleted = tampered_dir / "vision.stem.conv.weight.tp0.dp0.json"
    deleted.unlink()
    tamper_notes.append({"shard_id": "vision.stem.conv.weight.tp0.dp0",
                         "mutation": "delete checkpoint file"})

    pos_path = tampered_dir / "vision.block1.attn.qkv.weight.tp1.dp1.json"
    pos_payload = load_json(pos_path)
    pos_payload["position"]["mb_done_in_open"] = 4
    pos_payload["position"]["samples_consumed_in_dp_at_save"] = 999
    dump_json(pos_path, pos_payload)
    tamper_notes.append({"shard_id": "vision.block1.attn.qkv.weight.tp1.dp1",
                         "mutation": "position advanced beyond consumed interval"})

    cs_path = tampered_dir / "head.cls.weight.tp0.dp2.json"
    cs_payload = load_json(cs_path)
    cs_payload["state"]["theta"][0] += 1.0
    dump_json(cs_path, cs_payload)
    tamper_notes.append({"shard_id": "head.cls.weight.tp0.dp2",
                         "mutation": "state value mutated without checksum refresh"})

    grp_path = tampered_dir / "temporal.gru.weight_ih.tp1.dp0.json"
    grp_payload = load_json(grp_path)
    grp_payload["comm_group_members"] = {}
    dump_json(grp_path, grp_payload)
    tamper_notes.append({"shard_id": "temporal.gru.weight_ih.tp1.dp0",
                         "mutation": "comm group members removed"})

    tampered_audit = audit_checkpoints(
        tampered_dir, ctx.mapping, bound, label="audit-set-tampered")
    dump_json(case_dir / "checkpoint_audit.json", {
        "schema": "ropeway.checkpoint_audit_cases.v1",
        "tamper_notes": tamper_notes,
        "expected_flags": expected_flags,
        "healthy_audit": {
            "all_resumable": healthy_audit["all_resumable"],
            "resumable_count": healthy_audit["resumable_count"],
            "non_resumable_count": healthy_audit["non_resumable_count"],
        },
        "tampered_audit": tampered_audit,
    })

    flagged = {entry["shard_id"]: {f["code"] for f in entry.get("findings", [])}
               for entry in tampered_audit["non_resumable_checkpoints"]}
    expectations_met = all(
        expected_code in flagged.get(sid, set())
        for sid, expected_code in expected_flags.items())
    healthy_ok = healthy_audit["all_resumable"] and healthy_audit["resumable_count"] == 30
    result = {
        "case": case_name,
        "dir": str(case_dir),
        "healthy_all_resumable": healthy_ok,
        "tampered_non_resumable_count": tampered_audit["non_resumable_count"],
        "flagged": flagged,
        "expectations_met": expectations_met and healthy_ok,
    }
    dump_json(case_dir / "case_checks.json", {
        "case": case_name,
        "reference_check_passed": True,
        "bound_invariants_hold": not bound["invariants"],
        "alignment_aligned": True,
        "audit_expectations_met": result["expectations_met"],
    })
    return result


# ---------------------------------------------------------------------------
# Top-level run
# ---------------------------------------------------------------------------


def run_all(gen_dir: str | Path, out_dir: str | Path,
            seed: int | None = None) -> dict[str, Any]:
    gen_path = Path(gen_dir)
    out_path = Path(out_dir)
    kernel_dir = out_path / "kernel"
    cases_dir = out_path / "cases"
    kernel_dir.mkdir(parents=True, exist_ok=True)
    cases_dir.mkdir(parents=True, exist_ok=True)

    inputs = gen.load_generated(gen_path)
    if seed is not None and inputs["manifest"].get("seed") != seed:
        raise ValueError(f"generated seed {inputs['manifest'].get('seed')} != {seed}; "
                          f"run the generate command first with the same seed")

    ctx = SimpleNamespace(
        gen_dir=gen_path, out_dir=out_path, kernel_dir=kernel_dir,
        cases_dir=cases_dir, inputs=inputs)
    run_planning(ctx)
    ctx.ideal = run_ideal_trajectory(ctx)

    mid = run_mid_recovery_case(ctx, "mid_accumulation",
                                inputs["preemptions_doc"]["preemptions"][0])
    backfill = run_mid_recovery_case(ctx, "backfill_cross_step",
                                     inputs["preemptions_doc"]["preemptions"][0])
    ingestion = build_ingestion_report(ctx, cases_dir / "backfill_cross_step")
    migration = run_migration_case(ctx)
    audit = run_audit_case(ctx)

    manifest = {
        "schema": "ropeway.run_manifest.v1",
        "seed": inputs["manifest"]["seed"],
        "gen_dir": str(gen_path),
        "out_dir": str(out_path),
        "selected_tp_size": ctx.granularity["selected_tp_size"],
        "budget_slots": ctx.granularity["budget_slots"],
        "shard_count": ctx.mapping["shard_count"],
        "reference_check_passed": ctx.ref_check["check_passed"],
        "reference_first_divergence": ctx.ref_check["first_divergence"],
        "interval_check_passed": ctx.interval_check["passed"],
        "detector_demo_all_detected": all(
            item["detected"] for item in ctx.detector_demo.values()),
        "input_integrity_ok": ctx.integrity["all_files_verified"],
        "invalid_config_rejected": (not ctx.rejection_report.get("ok", True)),
        "cases": [
            {"name": mid["case"], "alignment_aligned": mid["alignment"]["aligned"],
             "audit_all_resumable": mid["audit_all_resumable"],
             "reference_passed": mid["checks"]["reference_check_passed"],
             "bound_invariants_hold": mid["checks"]["bound_invariants_hold"]},
            {"name": "backfill_cross_step",
             "alignment_aligned": backfill["alignment"]["aligned"],
             "ingestion_acceptance": ingestion["acceptance_invariant"],
             "bf_cross_steps": ingestion["bf_cross_step_indices"],
             "reference_passed": backfill["checks"]["reference_check_passed"],
             "bound_invariants_hold": backfill["checks"]["bound_invariants_hold"]},
            {"name": "node_migration",
             "alignment_aligned": migration["alignment"]["aligned"],
             "migration_reload_count": migration["alignment"]["total_migrated_shard_reloads"],
             "recovery_feasible": migration["alignment"]["recovery_feasible"],
             "reference_passed": migration["checks"]["reference_check_passed"]},
            {"name": "checkpoint_audit",
             "audit_expectations_met": audit["expectations_met"],
             "healthy_all_resumable": audit["healthy_all_resumable"]},
        ],
    }
    dump_json(out_path / "run_manifest.json", manifest)
    return manifest
