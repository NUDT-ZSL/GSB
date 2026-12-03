"""Incremental-vs-full consistency verification and impact localization.

After an incremental update we recompute the whole current dataset from the
persisted fragment files (full recompute) and compare its assembly partition,
validated edge set and candidate selection against the incremental run.  When
they differ, the report lists the exact fragments whose group assignment
changed and the exact pairs whose verdict / selection changed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .pipeline import full_recompute_from_store
from .store import LocalStore
from .util import dump_json


def computation_view(comp: dict) -> dict:
    matching = comp["matching"]
    grouping = comp["grouping"]
    verifications = comp["verifications"]
    return {
        "fragment_group": dict(grouping.get("fragment_group", {})),
        "group_members": {g["group_id"]: list(g["members"])
                          for g in grouping.get("groups", [])},
        "passed_pairs": {k for k, r in verifications.items() if r.get("pair_passed")},
        "verdicts": {k: bool(r.get("pair_passed")) for k, r in verifications.items()},
        "selected": set(matching.get("selected_pairs", [])),
    }


def stored_run_view(store: LocalStore, run_id: str | None = None) -> dict:
    run_id = run_id or store.latest_run_id()
    groups = store.load_groups(run_id)
    verifications = store.load_verifications(run_id)
    pair_rows = store.load_pair_rows(run_id)
    fragment_group: dict[str, str] = {}
    group_members = {}
    for g in groups:
        group_members[g["group_id"]] = list(g["members"])
        for fid in g["members"]:
            fragment_group[fid] = g["group_id"]
    selected = {r["pair_key"] for r in pair_rows if r.get("selected_for_validation")}
    return {
        "fragment_group": fragment_group,
        "group_members": group_members,
        "passed_pairs": {k for k, r in verifications.items() if r.get("pair_passed")},
        "verdicts": {k: bool(r.get("pair_passed")) for k, r in verifications.items()},
        "selected": selected,
    }


def diff_views(view_incremental: dict, view_full: dict) -> dict:
    changed_fragments: list[dict] = []
    all_fids = set(view_incremental["fragment_group"]) | set(view_full["fragment_group"])
    for fid in sorted(all_fids):
        gi = view_incremental["fragment_group"].get(fid)
        gf = view_full["fragment_group"].get(fid)
        if gi != gf:
            changed_fragments.append({
                "fragment_id": fid,
                "incremental_group": gi,
                "full_recompute_group": gf,
            })

    changed_pairs: list[dict] = []

    # 1) Consequential edges: the passed-validation set that drives grouping.
    for key in sorted(view_incremental["passed_pairs"] ^ view_full["passed_pairs"]):
        changed_pairs.append({
            "pair_key": key,
            "kind": "passed_edge_set",
            "incremental_passed": key in view_incremental["passed_pairs"],
            "full_recompute_passed": key in view_full["passed_pairs"],
        })

    # 2) Verdict agreement on the current candidate set (both selections).
    current_candidates = view_incremental["selected"] | view_full["selected"]
    for key in sorted(current_candidates):
        pi = view_incremental["verdicts"].get(key)
        pf = view_full["verdicts"].get(key)
        if pi != pf:
            changed_pairs.append({
                "pair_key": key,
                "kind": "verdict_on_candidate",
                "incremental_passed": pi,
                "full_recompute_passed": pf,
                "incremental_selected": key in view_incremental["selected"],
                "full_recompute_selected": key in view_full["selected"],
            })

    # 3) Candidate-selection set differences (ranking / threshold drift).
    for key in sorted(view_incremental["selected"] ^ view_full["selected"]):
        changed_pairs.append({
            "pair_key": key,
            "kind": "candidate_selection",
            "incremental_selected": key in view_incremental["selected"],
            "full_recompute_selected": key in view_full["selected"],
        })

    # Informational: carried historical verdicts for pairs no longer candidate.
    stale_carried = sorted(
        set(view_incremental["verdicts"]) - current_candidates
        - view_full["passed_pairs"]
    )

    # Group-level partition differences (member-set level) for extra clarity.
    partition_diffs = []
    inc_members = {frozenset(m) for m in view_incremental["group_members"].values()}
    full_members = {frozenset(m) for m in view_full["group_members"].values()}
    for members in sorted(inc_members - full_members, key=lambda s: sorted(s)):
        partition_diffs.append({"side": "incremental_only", "members": sorted(members)})
    for members in sorted(full_members - inc_members, key=lambda s: sorted(s)):
        partition_diffs.append({"side": "full_only", "members": sorted(members)})

    consistent = not changed_fragments and not changed_pairs and not partition_diffs
    return {
        "consistent": bool(consistent),
        "affected_fragments": changed_fragments,
        "affected_pairs": changed_pairs,
        "partition_differences": partition_diffs,
        "stale_carried_verdict_keys": stale_carried,
        "counts": {
            "changed_fragments": len(changed_fragments),
            "changed_pairs": len(changed_pairs),
            "partition_differences": len(partition_diffs),
            "stale_carried_verdicts": len(stale_carried),
        },
    }


def check_incremental_consistency(*, store: LocalStore, cfg: dict,
                                  templates_dir: str | Path,
                                  current_computation: dict | None = None,
                                  run_id: str | None = None,
                                  output_dir: str | Path | None = None) -> dict:
    """Compare the incremental/current result against a fresh full recompute."""
    full_comp = full_recompute_from_store(store, cfg, templates_dir)
    view_full = computation_view(full_comp)
    if current_computation is not None:
        view_inc = computation_view(current_computation)
        source = "in_memory_incremental_run"
    else:
        view_inc = stored_run_view(store, run_id)
        source = f"stored_run:{run_id or store.latest_run_id()}"

    report = {
        "check": "incremental_vs_full_recompute",
        "source": source,
        "full_recompute_fragments": len(full_comp["grouping"].get("fragment_group", {})),
        **diff_views(view_inc, view_full),
    }
    if output_dir is not None:
        dump_json(Path(output_dir) / "consistency.json", report)
    return report


def localize_impact_with_synthetic_mismatch() -> dict:
    """Self-test the localization logic on a fabricated mismatch.

    Used by the acceptance script to prove the diff locator reports the exact
    affected fragment and pair when consistency breaks.
    """
    inc = {
        "fragment_group": {"A": "GRP-X", "B": "GRP-X", "C": "GRP-Y"},
        "group_members": {"GRP-X": ["A", "B"], "GRP-Y": ["C"]},
        "passed_pairs": {"A|B"},
        "verdicts": {"A|B": True, "A|C": False},
        "selected": {"A|B", "A|C"},
    }
    full = {
        "fragment_group": {"A": "GRP-X", "B": "GRP-Z", "C": "GRP-Y"},
        "group_members": {"GRP-X": ["A"], "GRP-Z": ["B"], "GRP-Y": ["C"]},
        "passed_pairs": set(),
        "verdicts": {"A|B": False, "A|C": False},
        "selected": {"A|B", "A|C"},
    }
    diff = diff_views(inc, full)
    assert not diff["consistent"]
    affected_fids = {x["fragment_id"] for x in diff["affected_fragments"]}
    affected_pairs = {x["pair_key"] for x in diff["affected_pairs"]}
    assert affected_fids == {"B"}, affected_fids
    assert affected_pairs == {"A|B"}, affected_pairs
    return diff
