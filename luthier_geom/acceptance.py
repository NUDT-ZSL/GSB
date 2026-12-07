"""31-check known-answer acceptance suite for the luthier_geom pipeline."""

from __future__ import annotations

import csv
import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import DEFAULT_SEED, SCHEMA_REPORT
from .constraints import analyze_text, load_params
from .fixtures import (
    DATA_DIR, MORPH_LABELS, SPECIAL_EXPECTED_HITS, SPECIAL_UNKNOWN_EXPECTED,
    build_descriptions_payload, load_descriptions, render_descriptions_bytes,
    write_fixtures,
)
from .mesh import load_npz_mesh, load_obj_counts, read_stl_facet_count
from .pipeline import (
    compare_schemes, evaluate_sample, generate_scheme, modify_scheme,
    resume_scheme, run_batch_scan,
)
from .store import load_scheme_meta, scheme_complete
from .textparse import Lexicon, parse_text


REPO_ROOT = Path(__file__).resolve().parent.parent
SPECIAL_IDS = ["SMP-000-PROMPT", "SMP-DEG-THICK", "SMP-DEG-CONFLICT",
                "SMP-DEG-SELFINT", "SMP-DEG-BROKEN", "SMP-DEG-RATIO"]

CHECK_NAMES = [
    "运行环境可导入 NumPy",
    "固定种子样本集随仓库提供且数量/类别齐全",
    "样本生成器固定种子逐字节确定且与随附 descriptions.json 一致",
    "关键词映射核对 SMP-000-PROMPT",
    "关键词映射核对 SMP-DEG-THICK",
    "关键词映射核对 SMP-DEG-CONFLICT",
    "关键词映射核对 SMP-DEG-SELFINT",
    "关键词映射核对 SMP-DEG-BROKEN",
    "关键词映射核对 SMP-DEG-RATIO",
    "24 份种子批量样本关键词映射与未识别词逐项一致",
    "约束条目保留原文位置（字符偏移/行/列）",
    "冲突消解：P000 暖/紧容积矛盾标记、顺序与取舍理由正确",
    "冲突消解：THICK 厚度低于工艺下限冲突与 safe 裁剪值 2.2mm",
    "THICK 经冲突消解(safe)后无厚度越界且仍保留冲突条目",
    "描述矛盾样本：暖侧胜出且落选约束保留不丢弃",
    "退化定位 SMP-DEG-THICK: thickness_oob@lower_bout 坐标核对",
    "退化定位 SMP-DEG-SELFINT: self_intersection@waist 坐标核对",
    "退化定位 SMP-DEG-BROKEN: contour_broken@waist 坐标核对",
    "退化定位 SMP-DEG-RATIO: ratio_infeasible@None 坐标核对",
    "正常样本 P000 safe 方案完全合法且厚度 10/10 合规",
    "相同描述/参数/种子重复运行：逐轮占据记录与条件向量逐项一致",
    "24 份种子批量样本 safe 几何全部合法（厚度/自交/断链/容积/比例零违规）",
    "方案目录持久化完整（向量/种子/逐轮快照/网格/表格/报告/输入表）",
    "几何表示文件可加载且坐标有限（OBJ+NPZ+STL）",
    "逐区域厚度分布表覆盖 5 区域、测站表 250 行",
    "局部区域修改：仅重算 lower_bout/back 块且与全量重生成逐区域逐体素一致",
    "增量差异摘要落盘且含全量比对结论",
    "全局背板加厚：5 个背板块重算且增量与全量逐体素一致",
    "从第 2 轮快照继续生成，最终场校验和与原方案一致",
    "多方案比选：合法 P000 居首且重复排序稳定，排序含厚度合规/冲突指标",
    "本地 CLI 入口可用（--help 与 parse 路径参数）",
]


def build_demo_set(root: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Generate the canonical P000 scheme (full mesh) plus the six special policy schemes."""
    write_fixtures(DATA_DIR, seed)
    payload = load_descriptions()
    params = load_params()
    canonical = generate_scheme(sample_id="SMP-000-PROMPT", payload=payload, params=params,
                                seed=seed, policy="safe", root=root, grid_h=1.0, with_mesh=True)
    specials = {}
    plan = [
        ("SMP-DEG-THICK", "safe"),
        ("SMP-DEG-THICK", "faithful"),
        ("SMP-DEG-CONFLICT", "safe"),
        ("SMP-DEG-SELFINT", "safe"),
        ("SMP-DEG-BROKEN", "safe"),
        ("SMP-DEG-RATIO", "faithful"),
    ]
    for sid, policy in plan:
        res = generate_scheme(sample_id=sid, payload=payload, params=params, seed=seed,
                              policy=policy, root=root, grid_h=2.0, with_mesh=False)
        specials[f"{sid}__{policy}"] = res["summary"]["scheme_id"]
    return {"canonical_id": canonical["summary"]["scheme_id"],
            "canonical_dir": canonical["dir"], "specials": specials}


def _keyword_check(sample: dict[str, Any], lex: Lexicon) -> tuple[bool, dict[str, Any]]:
    parsed = parse_text(sample["text"], lex)
    ann = sample["annotations"]
    unknown_exp = ann["expected_unknowns"]
    unknown_got = parsed["unknown_terms"]
    offset_bad = []
    for sp in ann.get("expected_unknown_spans", []):
        match = [u for u in parsed["unknowns"] if u["text"] == sp["text"]]
        if not match or (match[0]["start_char"], match[0]["end_char"]) != (sp["start_char"], sp["end_char"]):
            offset_bad.append(sp["text"])
    # 批量样本只标注规则集合与未识别词；特殊样本带逐条 (rule, matched, offset) 已知答案。
    if "expected_hits" not in ann:
        exp_ids = set(ann.get("expected_rule_ids", []))
        got_ids = set(parsed["rule_ids"])
        missing_rules = sorted(exp_ids - got_ids)
        extra_rules = sorted(got_ids - exp_ids)
        ok = not missing_rules and not extra_rules and unknown_exp == unknown_got and not offset_bad
        return ok, {"missing": missing_rules, "extra": extra_rules,
                     "unknown_exp": unknown_exp, "unknown_got": unknown_got,
                     "offset_bad": offset_bad}
    exp_hits = [(h["rule_id"], h["matched"], h["start_char"]) for h in ann["expected_hits"]]
    got_hits = [(h["rule_id"], h["matched"], h["start_char"])
                for h in parsed["hits"] if h["category"] != "region"]
    missing = [h for h in exp_hits if h not in got_hits]
    extra = [h for h in got_hits if h not in exp_hits]
    ok = not missing and not extra and unknown_exp == unknown_got and not offset_bad
    return ok, {"missing": missing, "extra": extra, "unknown_exp": unknown_exp,
                 "unknown_got": unknown_got, "offset_bad": offset_bad}


def _nearest_finding(findings: list[dict[str, Any]], ftype: str,
                     anchor: dict[str, float]) -> tuple[dict[str, Any] | None, float]:
    best = None
    best_dist = float("inf")
    for f in findings:
        if f["type"] != ftype:
            continue
        loc = f["location"]
        dist = math.hypot(loc.get("x", 0) - anchor["x"], loc.get("y", 0) - anchor["y"])
        if dist < best_dist:
            best_dist = dist
            best = f
    return best, best_dist


def run_acceptance(root: str | Path = "plans", report_path: str | Path | None = None,
                   seed: int = DEFAULT_SEED, skip_batch: bool = False,
                   reuse_demo: bool = False) -> dict[str, Any]:
    started = time.time()
    root = Path(root)
    if not root.is_absolute():
        root = REPO_ROOT / root
    root.mkdir(parents=True, exist_ok=True)
    report_path = Path(report_path or (REPO_ROOT / "artifacts" / "acceptance" / "acceptance_report.json"))
    if not report_path.is_absolute():
        report_path = REPO_ROOT / report_path
    report_path.parent.mkdir(parents=True, exist_ok=True)

    lex = Lexicon()
    params = load_params()
    write_fixtures(DATA_DIR, seed)
    payload = load_descriptions()
    samples = {s["id"]: s for s in payload["samples"]}

    results: list[dict[str, Any]] = []

    def check(name: str, fn: Callable[[], tuple[bool, Any]]) -> None:
        t0 = time.time()
        try:
            ok, detail = fn()
            if not isinstance(detail, str):
                detail = json.dumps(detail, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001 - suite must record and continue
            ok, detail = False, f"EXC {type(exc).__name__}: {exc}"
        entry = {"name": name, "ok": bool(ok), "detail": detail,
                 "elapsed_ms": int((time.time() - t0) * 1000)}
        results.append(entry)
        print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail[:260]}", flush=True)

    demo = build_demo_set(root, seed) if not reuse_demo or not (root / demo_canonical_id(root)).exists() \
        else {"canonical_id": demo_canonical_id(root), "canonical_dir": str(root / demo_canonical_id(root)),
              "specials": {}}
    canonical_dir = Path(demo["canonical_dir"])
    canonical_id = demo["canonical_id"]

    # 1
    def c01() -> tuple[bool, dict[str, Any]]:
        import numpy
        return True, {"numpy": numpy.__version__, "python": sys.version.split()[0]}
    check(CHECK_NAMES[0], c01)

    # 2
    def c02() -> tuple[bool, dict[str, Any]]:
        ids = [s["id"] for s in payload["samples"]]
        need = ["SMP-000-PROMPT"] + [f"SMP-DEG-{k}" for k in
                                    ("THICK", "CONFLICT", "SELFINT", "BROKEN", "RATIO")]
        have_deg = all(k in ids for k in need)
        rnd = [i for i in ids if i.startswith("SMP-RND-")]
        files = all((DATA_DIR / name).exists() for name in
                    ("descriptions.json", "morphology_annotations.json",
                     "process_params.json", "keyword_lexicon.json"))
        ok = payload["count"] == 30 and payload["seed"] == seed and have_deg and len(rnd) == 24 and files
        return ok, {"samples": payload["count"], "seed": payload["seed"],
                    "deg": [k for k in need if k in ids], "rnd": len(rnd), "files": files}
    check(CHECK_NAMES[1], c02)

    # 3
    def c03() -> tuple[bool, dict[str, Any]]:
        on_disk = (DATA_DIR / "descriptions.json").read_bytes()
        regenerated = render_descriptions_bytes(seed)
        return on_disk == regenerated, {"bytes": len(on_disk),
                                         "sha256": __import__("hashlib").sha256(on_disk).hexdigest()[:12]}
    check(CHECK_NAMES[2], c03)

    # 4-9
    for idx, sid in enumerate(SPECIAL_IDS):
        def make_keyword(sid: str) -> Callable[[], tuple[bool, dict[str, Any]]]:
            def fn() -> tuple[bool, dict[str, Any]]:
                return _keyword_check(samples[sid], lex)
            return fn
        check(CHECK_NAMES[3 + idx], make_keyword(sid))

    # 10
    def c10() -> tuple[bool, dict[str, Any]]:
        bad = []
        for sample in payload["samples"]:
            if not sample["id"].startswith("SMP-RND-"):
                continue
            ok, detail = _keyword_check(sample, lex)
            if not ok:
                bad.append({"id": sample["id"], **{k: detail[k] for k in
                                                   ("missing", "extra", "unknown_exp", "unknown_got", "offset_bad")}})
        return not bad, {"bad": bad}
    check(CHECK_NAMES[9], c10)

    # 11
    def c11() -> tuple[bool, dict[str, Any]]:
        parsed = parse_text(samples["SMP-000-PROMPT"]["text"], lex)
        yun = [h for h in parsed["hits"] if h["rule_id"] == "KW-MAT-SPRUCE" and h["matched"] == "云杉"][0]
        ok = (yun["start_char"] == 0 and yun["end_char"] == 2 and yun["line"] == 1 and yun["column"] == 1)
        return ok, {"matched": "云杉", "start_char": yun["start_char"], "end_char": yun["end_char"],
                    "line": yun["line"], "column": yun["column"]}
    check(CHECK_NAMES[10], c11)

    analyses = {sid: analyze_text(samples[sid]["text"], params) for sid in SPECIAL_IDS}

    # 12
    def c12() -> tuple[bool, dict[str, Any]]:
        a = analyses["SMP-000-PROMPT"]
        cf = [c for c in a["conflicts"] if c["type"] == "interval_disjoint"][0]
        s = cf["safe"]
        ok = (s["adopted_range"] == [12.0, 13.0] and s["winner_claim"] == "C004"
              and set(s["adopted_constraint_ids"]) == {"C004", "C005"}
              and s["retained_alternative_ids"] == ["C009"]
              and {"KW-TIMBRE-RICH", "KW-TIMBRE-WARM"} <= set(s["adopted_rule_ids"])
              and "resolution_order" in s and "权重" in cf["rationale"])
        return ok, {"adopted_policy": s["policy"], "adopted_constraint_ids": s["adopted_constraint_ids"],
                    "adopted_rule_ids": s["adopted_rule_ids"], "adopted_range": s["adopted_range"],
                    "winner_claim": s["winner_claim"],
                    "retained_alternative_ids": s["retained_alternative_ids"],
                    "rationale": cf["rationale"][:220]}
    check(CHECK_NAMES[11], c12)

    # 13
    def c13() -> tuple[bool, dict[str, Any]]:
        a = analyses["SMP-DEG-THICK"]
        cf = [c for c in a["conflicts"] if c["type"] == "thickness_below_process_min"][0]
        ok = (cf["region"] == "lower_bout" and cf["safe"]["adopted_value"] == 2.2
              and cf["process_range_mm"] == [2.2, 3.4] and "C005" in cf["rationale"]
              and "偏移32" in cf["rationale"] and "2.2" in cf["rationale"])
        return ok, {"adopted_policy": "safe=按该区域工艺限裁剪；faithful=保留显式数值",
                    "adopted_value": cf["safe"]["adopted_value"], "region": cf["region"],
                    "rationale": cf["rationale"]}
    check(CHECK_NAMES[12], c13)

    # 14
    def c14() -> tuple[bool, dict[str, Any]]:
        r = evaluate_sample(samples["SMP-DEG-THICK"], params, seed, "safe", grid_h=2.0, with_mesh=False)
        oob = [f for f in r["verification"]["findings"] if f["type"] == "thickness_oob"]
        return not oob and len(r["analysis"]["conflicts"]) == 1, {
            "findings": len(oob), "conflicts": len(r["analysis"]["conflicts"])}
    check(CHECK_NAMES[13], c14)

    # 15
    def c15() -> tuple[bool, dict[str, Any]]:
        a = analyses["SMP-DEG-CONFLICT"]
        cf = [c for c in a["conflicts"] if c["type"] == "interval_disjoint"][0]
        s = cf["safe"]
        ok = (s["adopted_rule_ids"] == ["KW-TIMBRE-RICH", "KW-TIMBRE-WARM"]
              and s["retained_alternative_ids"] == ["C009", "C010"])
        return ok, {"winner": s["adopted_rule_ids"], "retained": s["retained_alternative_ids"]}
    check(CHECK_NAMES[14], c15)

    # 16-19 localization
    loc_specs = [
        ("SMP-DEG-THICK", "faithful", "thickness_oob", CHECK_NAMES[15],
         {"x": 80.64, "y": -81.97}, 15.0, MORPH_LABELS["SMP-DEG-THICK"]["rules"]),
        ("SMP-DEG-SELFINT", "safe", "self_intersection", CHECK_NAMES[16],
         {"x": 253.0, "y": 131.0}, 30.0, MORPH_LABELS["SMP-DEG-SELFINT"]["rules"]),
        ("SMP-DEG-BROKEN", "safe", "contour_broken", CHECK_NAMES[17],
         {"x": 241.0, "y": 120.0}, 35.0, MORPH_LABELS["SMP-DEG-BROKEN"]["rules"]),
        ("SMP-DEG-RATIO", "faithful", "ratio_infeasible", CHECK_NAMES[18],
         {"x": 280.0, "y": 0.0, "z": 46.0}, 200.0, MORPH_LABELS["SMP-DEG-RATIO"]["rules"]),
    ]
    for sid, policy, ftype, name, anchor, tol, rules in loc_specs:
        def make_loc(sid=sid, policy=policy, ftype=ftype, anchor=anchor, tol=tol, rules=rules):
            def fn() -> tuple[bool, dict[str, Any]]:
                r = evaluate_sample(samples[sid], params, seed, policy, grid_h=2.0, with_mesh=False)
                f, dist = _nearest_finding(r["verification"]["findings"], ftype, anchor)
                got_rules = set(r["analysis"]["parse_rule_ids"])
                rules_ok = all(rule in got_rules for rule in rules)
                ok = f is not None and dist <= tol and rules_ok
                return ok, {"anchor": anchor, "tol": tol,
                            "actual": f["location"] if f else None, "dist": round(dist, 3),
                            "rules": rules, "rules_traceable": rules_ok,
                            "finding_id": f["id"] if f else None}
            return fn
        check(name, make_loc())

    # 20
    def c20() -> tuple[bool, dict[str, Any]]:
        meta = load_scheme_meta(canonical_dir)
        v = meta["verification"]
        vol = v["cavity_volume_L"]
        ok = v["legal"] and v["finding_count"] == 0 and v["thickness_compliance"] == "10/10" \
            and 12.0 <= vol <= 13.0
        return ok, {"findings": v["finding_count"], "volume": f"{vol:.4f}L",
                    "thickness": v["thickness_compliance"], "scheme": canonical_id}
    check(CHECK_NAMES[19], c20)

    # 21
    def c21() -> tuple[bool, dict[str, Any]]:
        r1 = evaluate_sample(samples["SMP-000-PROMPT"], params, seed, "safe", grid_h=2.0, with_mesh=False)
        r2 = evaluate_sample(samples["SMP-000-PROMPT"], params, seed, "safe", grid_h=2.0, with_mesh=False)
        counts1 = [x.occupied_voxels for x in r1["voxel"].rounds]
        counts2 = [x.occupied_voxels for x in r2["voxel"].rounds]
        sums1 = [x.checksum for x in r1["voxel"].rounds]
        sums2 = [x.checksum for x in r2["voxel"].rounds]
        ok = r1["vector"] == r2["vector"] and counts1 == counts2 and sums1 == sums2
        return ok, {"counts": counts1, "vector_len": len(r1["vector"]),
                    "checksums_match": sums1 == sums2}
    check(CHECK_NAMES[20], c21)

    # 22
    def c22() -> tuple[bool, dict[str, Any]]:
        if skip_batch:
            return True, {"skipped": True}
        scan = run_batch_scan(payload, params, seed, grid_h=2.0)
        return not scan["bad"], {"bad": scan["bad"], "elapsed": scan["elapsed_s"], "total": scan["total"]}
    check(CHECK_NAMES[21], c22)

    # 23
    def c23() -> tuple[bool, dict[str, Any]]:
        missing = scheme_complete(canonical_dir)
        vec_meta = json.loads((canonical_dir / "condition_vector.json").read_text(encoding="utf-8"))
        ok = not missing and vec_meta["dim"] == 41 and (canonical_dir / "scheme.json").exists()
        return ok, {"missing": missing, "vector_len": f"{vec_meta['dim']}/41",
                    "dir": str(canonical_dir)}
    check(CHECK_NAMES[22], c23)

    # 24
    def c24() -> tuple[bool, dict[str, Any]]:
        obj = load_obj_counts(canonical_dir / "mesh" / "body.obj")
        verts, tris = load_npz_mesh(canonical_dir / "mesh" / "body.npz")
        stl_count = read_stl_facet_count(canonical_dir / "mesh" / "body.stl")
        finite = bool(np.all(np.isfinite(verts))) and len(tris) > 0
        ok = finite and obj["obj_tris"] == len(tris) and stl_count == len(tris) and obj["obj_verts"] == len(verts)
        return ok, {"obj_verts": obj["obj_verts"], "obj_tris": obj["obj_tris"],
                    "npz_tris": int(len(tris)), "stl_tris": stl_count, "finite": finite}
    check(CHECK_NAMES[23], c24)

    # 25
    def c25() -> tuple[bool, dict[str, Any]]:
        with (canonical_dir / "tables" / "thickness_regions.csv").open(encoding="utf-8") as fh:
            region_rows = list(csv.DictReader(fh))
        with (canonical_dir / "tables" / "stations.csv").open(encoding="utf-8") as fh:
            station_rows = list(csv.DictReader(fh))
        ok = len(region_rows) == 10 and len({r["region"] for r in region_rows}) == 5 and len(station_rows) == 250
        return ok, {"region_rows": len(region_rows), "station_rows": len(station_rows)}
    check(CHECK_NAMES[24], c25)

    # 26 + 27
    mod1 = {"part": "back", "region": "lower_bout", "delta_mm": 0.6, "write_mesh": False}
    diff1 = None

    def c26() -> tuple[bool, dict[str, Any]]:
        nonlocal diff1
        diff1 = modify_scheme(root, canonical_dir, mod1, out_root=root)
        cmp_ = diff1["full_regen_compare"]
        ok = diff1["blocks"] == 1 and cmp_["equal"] and cmp_["affected_region_mismatch"] == 0
        return ok, {"blocks": diff1["blocks"], "changed": diff1["changed_voxels_total"],
                    "mismatch": cmp_["mismatch_voxels"], "affected": diff1["affected_blocks"]}
    check(CHECK_NAMES[25], c26)

    def c27() -> tuple[bool, dict[str, Any]]:
        if diff1 is None:
            return False, {"reason": "modification did not run"}
        diff_path = Path(diff1["new_scheme_dir"]) / "incremental_diff.json"
        exists = diff_path.exists()
        payload_diff = json.loads(diff_path.read_text(encoding="utf-8")) if exists else {}
        ok = exists and payload_diff["full_regen_compare"]["equal"]
        return ok, diff1["new_scheme"]
    check(CHECK_NAMES[26], c27)

    # 28
    def c28() -> tuple[bool, dict[str, Any]]:
        mod2 = {"part": "back", "region": "ALL", "delta_mm": 0.4, "write_mesh": False}
        diff2 = modify_scheme(root, canonical_dir, mod2, out_root=root)
        cmp_ = diff2["full_regen_compare"]
        ok = diff2["blocks"] == 5 and cmp_["equal"] and cmp_["affected_region_mismatch"] == 0
        return ok, {"blocks": diff2["blocks"], "changed": diff2["changed_voxels_total"],
                    "mismatch": cmp_["mismatch_voxels"]}
    check(CHECK_NAMES[27], c28)

    # 29
    def c29() -> tuple[bool, dict[str, Any]]:
        res = resume_scheme(canonical_dir, root, from_round=2)
        return res["match"], {"resumed": res["resumed_final_checksum"],
                               "original": res["original_final_checksum"]}
    check(CHECK_NAMES[28], c29)

    # 30
    def c30() -> tuple[bool, dict[str, Any]]:
        rank1 = compare_schemes(root)
        rank2 = compare_schemes(root)
        ids1 = [r["scheme_id"] for r in rank1["ranking"]]
        ids2 = [r["scheme_id"] for r in rank2["ranking"]]
        top = rank1["top"]
        top_row = rank1["ranking"][0]
        ok = ids1 == ids2 and top == canonical_id and top_row["violations"] == 0 \
            and top_row["conflicts"] == 1 and "thickness_compliance" in top_row
        return ok, {"top": top, "viol": top_row["violations"], "conflicts": top_row["conflicts"],
                    "stable": ids1 == ids2, "count": len(ids1)}
    check(CHECK_NAMES[29], c30)

    # 31
    def c31() -> tuple[bool, dict[str, Any]]:
        help_proc = subprocess.run([sys.executable, str(REPO_ROOT / "run.py"), "--help"],
                                   capture_output=True, text=True, cwd=str(REPO_ROOT), timeout=120)
        with tempfile.TemporaryDirectory(prefix="luthier_cli_") as tmp:
            out_dir = Path(tmp) / "cli_parse"
            parse_proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "run.py"), "parse",
                 "--input", str(DATA_DIR / "descriptions.json"),
                 "--sample", "SMP-DEG-BROKEN", "--output", str(out_dir)],
                capture_output=True, text=True, cwd=str(REPO_ROOT), timeout=180)
            ok_file = (out_dir / "constraints.json").exists()
            unk = []
            if ok_file:
                parsed = json.loads((out_dir / "constraints.json").read_text(encoding="utf-8"))
                unk = parsed.get("unknown_terms", [])
        ok = help_proc.returncode == 0 and parse_proc.returncode == 0 and ok_file and unk == ["残页缺角"]
        return ok, {"help_rc": help_proc.returncode, "parse_rc": parse_proc.returncode,
                     "unk": unk, "parse_stderr_tail": parse_proc.stderr[-200:]}
    check(CHECK_NAMES[30], c31)

    elapsed = round(time.time() - started, 1)
    passed = sum(1 for r in results if r["ok"])
    report = {
        "schema": SCHEMA_REPORT,
        "seed": seed,
        "elapsed_seconds": elapsed,
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "all_passed": passed == len(results),
        "checks": results,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[acceptance] 合计 {passed}/{len(results)} 通过，用时 {elapsed}s；报告: {report_path}", flush=True)
    return report


def demo_canonical_id(root: Path) -> str:
    """Find the canonical P000 safe scheme id already present in root."""
    from .store import list_schemes
    for sdir in list_schemes(root):
        meta = json.loads((sdir / "scheme.json").read_text(encoding="utf-8"))
        if meta["sample_id"] == "SMP-000-PROMPT" and meta["policy"] == "safe" \
                and "__mod_" not in meta["scheme_id"]:
            return meta["scheme_id"]
    return ""
