"""验收自检：固定种子一致性、两类卡住归因、账目求和、中断恢复等价。"""

import json
import os
import shutil
import tempfile

from declaration import E_STAGE_DECL, DeclarationError, validate_declaration
from generator import SCENARIOS, generate_scenario
from kernel import (
    ATTR_PROTECT,
    ATTR_STABLE,
    DIFF_BATCH_ATTRIBUTION,
    DIFF_TIME_ALIGNMENT,
    VERDICT_COMPLETED,
    VERDICT_HELD,
    RolloutKernel,
)

_RESULTS = []


def _check(name, condition, detail=""):
    _RESULTS.append((name, bool(condition), detail))
    mark = "PASS" if condition else "FAIL"
    print("[%s] %s%s" % (mark, name, (" -- " + detail) if detail and not condition else ""))


def _load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def _run(workdir, scenario, stop_after=None, reset=False, regen=True):
    """Run a scenario to (partial) completion, return (view, ground_truth)."""
    outdir = os.path.join(workdir, "generated", scenario)
    if reset:
        shutil.rmtree(outdir, ignore_errors=True)
    if regen:
        generated = generate_scenario(scenario, outdir)
    else:
        generated = {
            "ground_truth": None,
            "paths": {
                "declaration": os.path.join(outdir, "declaration.json"),
                "ticks": os.path.join(outdir, "ticks.json"),
            },
        }
    declaration = validate_declaration(_load_json(generated["paths"]["declaration"]))
    state_dir = os.path.join(outdir, "state")
    os.makedirs(state_dir, exist_ok=True)
    kernel = RolloutKernel(declaration, state_dir)
    kernel.load_or_init()
    ticks = _load_json(generated["paths"]["ticks"])
    processed = 0
    for entry in ticks[kernel.next_tick_index:]:
        if stop_after is not None and processed >= stop_after:
            break
        kernel.process_tick(entry)
        kernel.save_state()
        processed += 1
    if kernel.next_tick_index < len(ticks):
        kernel.save_state()
        return None, generated["ground_truth"]
    kernel.finish()
    kernel.save_state()
    return kernel.export_view(), generated["ground_truth"]


def check_determinism(base):
    dir_a = os.path.join(base, "det_a")
    dir_b = os.path.join(base, "det_b")
    generate_scenario("normal", dir_a)
    generate_scenario("normal", dir_b)
    for name in ("declaration.json", "ticks.json", "ground_truth.json"):
        with open(os.path.join(dir_a, name), "rb") as fh:
            blob_a = fh.read()
        with open(os.path.join(dir_b, name), "rb") as fh:
            blob_b = fh.read()
        _check("determinism:%s" % name, blob_a == blob_b)


def check_normal(base):
    view, truth = _run(base, "normal", reset=True)
    _check("normal:matches_ground_truth", view == truth)
    _check("normal:completed", view["stages"][-1]["verdict"] == VERDICT_COMPLETED)
    for stage in view["stages"]:
        _check(
            "normal:ratio:%s" % stage["stage_id"],
            abs(stage["planned_percent"] - stage["actual_percent"]) < 1e-6,
            "planned=%s actual=%s" % (stage["planned_percent"], stage["actual_percent"]),
        )
        _check(
            "normal:sum:%s" % stage["stage_id"],
            sum(stage["by_version"].values()) == stage["requests"],
        )
    totals = view["totals"]
    _check(
        "normal:total_sum",
        sum(totals["by_version"].values()) == totals["requests"]
        == sum(s["requests"] for s in view["stages"]),
    )
    _check("normal:no_diffs", not view["diffs"])
    receipt_errors = totals["responses"].get("receipt_error", 0)
    _check("normal:receipt_errors_present", receipt_errors > 0,
           "expected receipt_error responses in stage-1")
    stage1 = view["stages"][0]
    _check(
        "normal:receipt_errors_in_stage1",
        stage1["responses"].get("receipt_error", 0) == receipt_errors,
    )


def check_short_dwell(base):
    view, truth = _run(base, "short-dwell", reset=True)
    _check("short-dwell:matches_ground_truth", view == truth)
    last = view["stages"][-1]
    _check(
        "short-dwell:held_stable",
        last["verdict"] == VERDICT_HELD and last["attribution"] == ATTR_STABLE,
        "verdict=%s attribution=%s" % (last["verdict"], last["attribution"]),
    )
    stage = SCENARIOS["short-dwell"]["declaration"]["stages"][1]
    _check("short-dwell:dwell_below_min", last["dwell"] < stage["min_stable_ticks"])


def check_protection(base):
    view, truth = _run(base, "protection", reset=True)
    _check("protection:matches_ground_truth", view == truth)
    last = view["stages"][-1]
    _check(
        "protection:held_protection",
        last["verdict"] == VERDICT_HELD and last["attribution"] == ATTR_PROTECT,
        "verdict=%s attribution=%s" % (last["verdict"], last["attribution"]),
    )
    _check(
        "protection:exceeded_ratio",
        last["exceeded_ratio"] == 10 and last["affected_stage"] == "stage-2",
        "exceeded=%s affected=%s" % (last["exceeded_ratio"], last["affected_stage"]),
    )
    _check("protection:holds_logged", any(
        ATTR_PROTECT in hold["reasons"] for hold in view["holds"]))


def check_invalid_declarations():
    for scenario, expected_stage in (("invalid-sum", "stage-3"), ("invalid-protection", None)):
        try:
            validate_declaration(SCENARIOS[scenario]["declaration"])
        except DeclarationError as exc:
            _check(
                "invalid:%s" % scenario,
                exc.code == E_STAGE_DECL and exc.stage_id == expected_stage,
                "code=%s stage=%s" % (exc.code, exc.stage_id),
            )
        else:
            _check("invalid:%s" % scenario, False, "declaration was accepted")


def check_interrupt_resume(base):
    view_straight, _ = _run(os.path.join(base, "straight"), "normal", reset=True)
    workdir = os.path.join(base, "resumed")
    partial, _ = _run(workdir, "normal", stop_after=5, reset=True)
    _check("resume:partial_run_stopped", partial is None)
    view_resumed, _ = _run(workdir, "normal")
    _check("resume:ledger_identical", view_resumed == view_straight)


def check_diff_attribution(base):
    workdir = os.path.join(base, "tamper_batch")
    generated = generate_scenario("normal", os.path.join(workdir, "generated", "normal"))
    ticks = _load_json(generated["paths"]["ticks"])
    ticks[3]["batch"] = ticks[3]["batch"][:-1]
    _write_json(generated["paths"]["ticks"], ticks)
    view, _ = _run(workdir, "normal", regen=False)
    _check("diff:batch_attribution", any(
        d["attribution"] == DIFF_BATCH_ATTRIBUTION for d in view["diffs"]),
        "diffs=%s" % view["diffs"])

    workdir = os.path.join(base, "tamper_tick")
    generated = generate_scenario("normal", os.path.join(workdir, "generated", "normal"))
    ticks = _load_json(generated["paths"]["ticks"])
    del ticks[3]
    ticks[3]["batch"] = ticks[3]["batch"][:-1]
    _write_json(generated["paths"]["ticks"], ticks)
    view, _ = _run(workdir, "normal", regen=False)
    _check("diff:time_alignment", any(
        d["attribution"] == DIFF_TIME_ALIGNMENT for d in view["diffs"]),
        "diffs=%s" % view["diffs"])


def run():
    base = tempfile.mkdtemp(prefix="rollout-selfcheck-")
    try:
        check_determinism(os.path.join(base, "det"))
        check_normal(os.path.join(base, "normal"))
        check_short_dwell(os.path.join(base, "dwell"))
        check_protection(os.path.join(base, "protect"))
        check_invalid_declarations()
        check_interrupt_resume(os.path.join(base, "resume"))
        check_diff_attribution(os.path.join(base, "diff"))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    failed = [name for name, ok, _ in _RESULTS if not ok]
    print("自检完成: %d 项通过, %d 项失败" % (len(_RESULTS) - len(failed), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(run())
