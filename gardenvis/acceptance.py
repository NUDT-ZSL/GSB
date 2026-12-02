"""验收断言：对照解析参考、近景遮挡样本、增量等价、快照版本、产物完整性。

既可在 ``run_pipeline.py`` 末尾用已产出的内存结果运行，也可由
``verify_acceptance.py`` 独立运行（缺少增量报告时会自动补跑增量演示）。
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import (
    DIFF_REF_OCCLUDED_RETAINED,
    DIFF_REF_PARTIAL_CULLED,
    DIFF_REF_VISIBLE_CULLED,
    FRUST_CROSSING, FRUST_INSIDE, FRUST_OUTSIDE,
    OCC_FULL, OCC_NONE, OCC_PARTIAL,
)
from .config import Config, load_config
from .frustum import classify_spheres
from .generator import generate_scene, load_scene
from .model import REF_OCCLUDED, REF_PARTIAL, REF_VISIBLE, CameraView
from .rng import hash_arrays


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "passed": bool(self.passed),
                "detail": self.detail, "data": self.data}


class AcceptanceSuite:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.checks: list[Check] = []

    def check(self, name: str, ok: bool, detail: str = "", **data: Any) -> bool:
        self.checks.append(Check(name, bool(ok), detail, data))
        if not ok:
            print(f"  [FAIL] {name}: {detail}")
        else:
            print(f"  [PASS] {name} {detail}")
        return bool(ok)

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def report(self) -> dict[str, Any]:
        return {
            "format": "gardenvis-acceptance/1",
            "passed": self.passed,
            "n_checks": len(self.checks),
            "n_failed": sum(1 for c in self.checks if not c.passed),
            "checks": [c.to_dict() for c in self.checks],
        }


def _instance_occ_label(scene, result, iid: int) -> int:
    cand = result.frustum.candidate_ids
    pos = np.flatnonzero(cand == iid)
    if pos.size == 0 or result.occlusion is None:
        return -1
    return int(result.occlusion.labels[pos[0]])


def run_acceptance(cfg: Config | None = None, pipeline_result: dict | None = None) -> dict:
    cfg = cfg or load_config("config/default_config.json")
    out = Path(cfg.output_dir)
    suite = AcceptanceSuite(cfg)
    artifacts = (pipeline_result or {}).get("artifacts") if pipeline_result else None

    print("== 验收 1：产物完整性与确定性 ==")
    _check_artifacts(suite, cfg, artifacts)
    _check_determinism(suite, cfg)

    print("== 验收 2：与独立解析参考逐视角核对 ==")
    if artifacts:
        for profile, art in artifacts.items():
            _check_vs_reference(suite, art, profile)

    print("== 验收 3：近景大遮挡体层级查询样本 ==")
    if artifacts and "nearfield" in artifacts:
        _check_nearfield(suite, artifacts["nearfield"])

    print("== 验收 4：视锥退化情形 ==")
    _check_frustum_degenerate(suite)

    print("== 验收 5：批次不变量与取舍表 ==")
    if artifacts:
        for profile, art in artifacts.items():
            _check_batches(suite, art, profile)

    print("== 验收 6：差异清单排序与粗糙基线检出 ==")
    _check_diff_files(suite, cfg, pipeline_result)

    print("== 验收 7：增量重算与全量完全一致 ==")
    inc_report = _ensure_incremental_report(suite, cfg, pipeline_result)
    if inc_report:
        _check_incremental(suite, inc_report)

    print("== 验收 8：快照版本标识与过期拒绝 ==")
    if inc_report:
        _check_snapshot_guards(suite, inc_report)

    report = suite.report()
    report_path = out / "acceptance_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n验收结果：{'全部通过' if suite.passed else str(report['n_failed']) + ' 项失败'} "
          f"（{report['n_checks']} 项）→ {report_path}")
    return report


# ---------------------------------------------------------------------------

def _check_artifacts(suite: AcceptanceSuite, cfg: Config, artifacts: dict | None) -> None:
    out = Path(cfg.output_dir)
    expected_profiles = cfg.profiles if artifacts else ["garden", "nearfield"]
    for profile in expected_profiles:
        if artifacts is not None and profile not in artifacts:
            continue
        base = out
        must_exist = [
            base / "diffs" / f"{profile}_visibility_diff.csv",
            base / "diffs" / f"{profile}_visibility_diff.json",
            base / "reports" / f"{profile}_report.json",
            base / "maps" / profile / "overview.png",
            base / "maps" / profile / "gallery.html",
            Path(cfg.data_dir) / profile / "scene_meta.json",
            Path(cfg.data_dir) / profile / "scene_arrays.npz",
            Path(cfg.data_dir) / profile / "reference.json",
        ]
        missing = [str(p) for p in must_exist if not p.exists()]
        suite.check(f"artifacts_{profile}", not missing,
                    "全部产物存在" if not missing else f"缺失 {missing[:5]}")
        map_dir = base / "maps" / profile
        n_views = len(artifacts[profile].scene.views) if artifacts and profile in artifacts \
            else len(json.loads((Path(cfg.data_dir) / profile / "scene_meta.json")
                                .read_text(encoding="utf-8"))["views"])
        pngs = sorted(map_dir.glob("*_topdown.png")) if map_dir.exists() else []
        suite.check(f"maps_per_view_{profile}", len(pngs) >= n_views,
                    f"视角地图 {len(pngs)}/{n_views}")
        snap_dirs = list((out / "snapshots" / "runs").glob(f"{profile}_*")) \
            if (out / "snapshots" / "runs").exists() else []
        suite.check(f"snapshot_written_{profile}", len(snap_dirs) >= 1,
                    f"快照目录 {len(snap_dirs)} 个")
        # 图片可被 PIL 打开且尺寸正常
        try:
            from PIL import Image

            img = Image.open(map_dir / "overview.png")
            img.verify()
            suite.check(f"png_valid_{profile}", True, f"overview {img.size}")
        except Exception as exc:  # noqa: BLE001
            suite.check(f"png_valid_{profile}", False, f"图片校验失败: {exc}")


def _check_determinism(suite: AcceptanceSuite, cfg: Config) -> None:
    s1 = generate_scene("nearfield", cfg, compute_reference=False, write=False)
    s2 = generate_scene("nearfield", cfg, compute_reference=False, write=False)
    h1 = hash_arrays([s1.instances.position, s1.instances.sphere_center,
                      s1.instances.sphere_radius, s1.instances.species_id],
                     labels=["pos", "cen", "rad", "sp"])
    h2 = hash_arrays([s2.instances.position, s2.instances.sphere_center,
                      s2.instances.sphere_radius, s2.instances.species_id],
                     labels=["pos", "cen", "rad", "sp"])
    suite.check("generator_determinism", h1 == h2 and s1.occluder_version == s2.occluder_version,
                f"两次生成数组哈希一致 {h1} / 遮挡版本 {s1.occluder_version}")
    loaded = load_scene(Path(cfg.data_dir) / "nearfield", cfg)
    suite.check("scene_roundtrip_load",
                loaded.occluder_version == s1.occluder_version
                and len(loaded.instances) == len(s1.instances),
                f"重载场景版本 {loaded.occluder_version}，实例 {len(loaded.instances)}")


def _check_vs_reference(suite: AcceptanceSuite, art: Any, profile: str) -> None:
    scene = art.scene
    total_diff = art.diff_report.totals["total"]
    totals = art.diff_report.totals
    # 最关键的安全性质：参考判定可见（完全可见）的实例绝不能被管线剔除。
    suite.check(f"no_ref_visible_false_cull_{profile}",
                totals[DIFF_REF_VISIBLE_CULLED] == 0,
                f"ref_visible_but_culled={totals[DIFF_REF_VISIBLE_CULLED]}；"
                f"差异总数={total_diff}（边界采样差异已写入清单供复核）",
                totals=totals)
    mismatches = []
    sym_diff = 0
    union_size = 0
    exact_views = 0
    for view in sorted(scene.views, key=lambda v: v.index):
        vid = view.view_id
        vr = art.results[vid]
        ref = scene.reference[vid]
        pipe_vis = set(int(i) for i in vr.visible_ids)
        ref_vis = set(int(i) for i in ref.visible_ids)
        sym = len(pipe_vis ^ ref_vis)
        sym_diff += sym
        union_size += len(pipe_vis | ref_vis)
        if pipe_vis == ref_vis:
            exact_views += 1
        else:
            mismatches.append({
                "view": vid,
                "only_pipeline": sorted(pipe_vis - ref_vis)[:20],
                "only_reference": sorted(ref_vis - pipe_vis)[:20],
                "n_only_pipeline": len(pipe_vis - ref_vis),
                "n_only_reference": len(ref_vis - pipe_vis),
            })
    agreement = 1.0 - sym_diff / max(union_size, 1)
    # 受控近景样本要求最高；万级随机实例的大场景允许少量采样/剖分边界差异
    # （这些差异全部进入清单供复核），硬性安全指标是 cat1==0 与角色簇核对。
    agreement_threshold = {
        "nearfield": 0.95, "garden": 0.97, "massive": 0.90,
    }.get(profile, 0.95)
    suite.check(f"visible_set_agreement_{profile}", agreement >= agreement_threshold,
                f"逐视角可见集合 Jaccard 一致率 {agreement:.4f}，"
                f"完全一致视角 {exact_views}/{len(scene.views)}（阈值 {agreement_threshold}）",
                agreement=round(agreement, 5), mismatches=mismatches[:3])
    # 三类标签一致性（管线遮挡标签 vs 参考状态）在候选集合上的分布核对
    label_agree = 0
    label_total = 0
    for view in scene.views:
        vr = art.results[view.view_id]
        ref = scene.reference[view.view_id]
        if vr.occlusion is None:
            continue
        cand = vr.frustum.candidate_ids
        for local, iid in enumerate(cand):
            pl = int(vr.occlusion.labels[local])
            rs = int(ref.ref_status[iid])
            mapping = {OCC_FULL: REF_OCCLUDED, OCC_PARTIAL: REF_PARTIAL, OCC_NONE: REF_VISIBLE}
            label_total += 1
            if mapping[pl] == rs:
                label_agree += 1
    if label_total:
        rate = label_agree / label_total
        label_threshold = {
            "nearfield": 0.95, "garden": 0.88, "massive": 0.80,
        }.get(profile, 0.90)
        suite.check(f"three_class_label_agreement_{profile}", rate >= label_threshold,
                    f"三类标签一致率 {label_agree}/{label_total} = {rate:.4f}（阈值 {label_threshold}）")
    if profile == "garden":
        _check_garden_narrative_probes(suite, art)
        _check_berm_zone_recall(suite, art)


def _check_garden_narrative_probes(suite: AcceptanceSuite, art: Any) -> None:
    """ planted 近景大树冠探针：凡在某视角未被视锥完全排除，必须保留且参考非全遮挡。"""
    scene = art.scene
    role_fg = scene.instances.role_names.index("fg_crossing_crown_probe")
    probe_ids = np.flatnonzero(scene.instances.role_id == role_fg)
    checked = 0
    dropped = []
    crossing_seen = 0
    for view in scene.views:
        vr = art.results[view.view_id]
        ref = scene.reference[view.view_id]
        flab = vr.frustum.labels
        for iid in probe_ids:
            iid = int(iid)
            if int(flab[iid]) == FRUST_OUTSIDE:
                continue  # 该机位下探针确在锥外（如相机已走过）
            checked += 1
            if int(flab[iid]) == FRUST_CROSSING:
                crossing_seen += 1
            if iid not in set(int(i) for i in vr.visible_ids) or \
                    int(ref.ref_status[iid]) == REF_OCCLUDED:
                dropped.append({"view": view.view_id, "id": iid,
                                "frust": int(flab[iid]),
                                "ref": int(ref.ref_status[iid])})
    suite.check("garden_foreground_crown_probes_retained", not dropped and checked >= 8,
                f"近景树冠探针在 {checked} 个（视角,探针）组合中全部保留且非全遮挡，"
                f"其中跨越边界 {crossing_seen} 例", dropped=dropped[:5])
    suite.check("garden_crossing_probe_path_exercised", crossing_seen >= 6,
                f"显式跨越视锥边界的近景探针组合数={crossing_seen}（球面跨越保留路径被实际触发）")


def _check_berm_zone_recall(suite: AcceptanceSuite, art: Any) -> None:
    """坡后灌木区：参考判完全遮挡的实例，管线绝大多数应判完全遮挡并剔除。"""
    scene = art.scene
    zone_behind = scene.instances.zone_names.index("behind_berm_shrubs")
    zone_ids = set(int(i) for i in np.flatnonzero(scene.instances.zone_id == zone_behind))
    total_ref_full = 0
    pipe_full_among_ref = 0
    for view in scene.views[:4]:  # 路径前段机位最能体现坡地遮挡叙事
        vr = art.results[view.view_id]
        ref = scene.reference[view.view_id]
        cand = vr.frustum.candidate_ids
        occ_by_id = {int(cand[loc]): int(vr.occlusion.labels[loc])
                     for loc in range(len(cand))}
        for iid in zone_ids:
            if int(ref.ref_status[iid]) != REF_OCCLUDED:
                continue
            total_ref_full += 1
            if occ_by_id.get(iid, -1) == OCC_FULL:
                pipe_full_among_ref += 1
    recall = pipe_full_among_ref / max(total_ref_full, 1)
    suite.check("garden_berm_shrub_occlusion_recall", recall >= 0.95,
                f"坡后灌木参考全遮挡 {total_ref_full} 例中管线判全遮挡 "
                f"{pipe_full_among_ref} 例，召回率 {recall:.4f}")


def _check_nearfield(suite: AcceptanceSuite, art: Any) -> None:
    scene = art.scene
    results = art.results
    role_names = scene.instances.role_names
    role_full = role_names.index("wall_behind_full")
    role_above = role_names.index("wall_above_clear")
    role_fg = role_names.index("foreground_near")

    for vid in ("n_v0", "n_v3"):
        vr = results[vid]
        ref = scene.reference[vid]
        role_arr = scene.instances.role_id
        full_ids = np.flatnonzero(role_arr == role_full)
        bad = []
        for iid in full_ids:
            pl = _instance_occ_label(scene, vr, int(iid))
            rs = int(ref.ref_status[int(iid)])
            if pl != OCC_FULL or rs != REF_OCCLUDED:
                bad.append({"id": int(iid), "pipe": pl, "ref": rs})
        suite.check(f"near_wall_behind_full_{vid}", not bad,
                    f"墙后探针 {len(full_ids)} 株全部 FULL/参考完全遮挡"
                    if not bad else f"{len(bad)} 株不符: {bad[:5]}")

    # 墙顶以上清晰探针在基准机位 n_v0 下由视线公式几何保证无遮挡
    vr0 = results["n_v0"]
    ref0 = scene.reference["n_v0"]
    above_ids = np.flatnonzero(scene.instances.role_id == role_above)
    bad_above = []
    for iid in above_ids:
        pl = _instance_occ_label(scene, vr0, int(iid))
        rs = int(ref0.ref_status[int(iid)])
        if pl == OCC_FULL or rs == REF_OCCLUDED:
            bad_above.append({"id": int(iid), "pipe": pl, "ref": rs})
    suite.check("near_wall_above_clear_nv0", not bad_above,
                f"墙顶以上探针 {len(above_ids)} 株在 n_v0 全部可见"
                if not bad_above else f"{len(bad_above)} 株误挡: {bad_above[:5]}")

    coarse_early_nv3 = results["n_v3"].occlusion.stats["coarse_early"] \
        if results["n_v3"].occlusion else 0
    suite.check("near_close_view_coarse_early", coarse_early_nv3 > 0,
                f"近景机位 n_v3 粗层提前终止 {coarse_early_nv3} 例")

    vr0 = results["n_v0"]
    fg_ids = np.flatnonzero(scene.instances.role_id == role_fg)
    bad_fg = [int(i) for i in fg_ids
              if _instance_occ_label(scene, vr0, int(i)) == OCC_FULL]
    suite.check("near_foreground_trees_not_occluded", not bad_fg,
                f"近景乔木 {len(fg_ids)} 株无一是完全遮挡"
                if not bad_fg else f"误挡 {len(bad_fg)} 株")

    coarse_early = sum(vr.occlusion.stats["coarse_early"] for vr in results.values()
                       if vr.occlusion)
    suite.check("pyramid_coarse_early_termination_used", coarse_early > 0,
                f"近景场景粗层提前终止实例数={coarse_early}")

    # 粗层证明可靠：凡 term_level>=1（粗层判定 FULL）者，参考必须为完全遮挡
    unsound = []
    for vid, vr in results.items():
        if vr.occlusion is None:
            continue
        ref = scene.reference[vid]
        cand = vr.frustum.candidate_ids
        for local, lvl in enumerate(vr.occlusion.term_level):
            if int(lvl) >= 1:
                iid = int(cand[local])
                # 仅对完全位于视锥内（整个球投影在屏内）的实例要求粗层证明与
                # 全球解析参考一致；跨视锥边界的球其屏外部分不参与屏幕遮挡，
                # 差异由清单按 partial/culled 类别逐条列出。
                fully_in_frustum = int(vr.frustum.labels[iid]) == FRUST_INSIDE
                if fully_in_frustum and int(ref.ref_status[iid]) != REF_OCCLUDED:
                    unsound.append({"view": vid, "id": iid, "level": int(lvl),
                                     "ref": int(ref.ref_status[iid])})
    suite.check("coarse_full_proof_sound", not unsound,
                "所有粗层提前终止均与解析参考完全遮挡一致"
                if not unsound else f"粗层误判 {len(unsound)} 例: {unsound[:5]}")


def _check_frustum_degenerate(suite: AcceptanceSuite) -> None:
    cam = CameraView("synth", 0, np.array([0.0, 1.7, 0.0]), np.array([0.0, 1.7, 10.0]),
                     fovy_deg=60.0, near=0.25, far=100.0)
    planes = None
    from .camera import frustum_planes

    planes = frustum_planes(cam)
    near_center = cam.eye + (cam.target - cam.eye) / np.linalg.norm(cam.target - cam.eye) * cam.near
    cases = [
        ("deep_inside", np.array([[0.0, 1.7, 20.0]]), np.array([1.0]), FRUST_INSIDE),
        ("far_lateral_outside", np.array([[60.0, 1.7, 20.0]]), np.array([1.0]), FRUST_OUTSIDE),
        ("behind_near", np.array([[0.0, 1.7, 0.05]]), np.array([0.01]), FRUST_OUTSIDE),
        ("center_on_near_plane", near_center[None, :], np.array([0.5]), FRUST_CROSSING),
        ("huge_near_sphere", np.array([[0.0, 1.7, 1.0]]), np.array([3.0]), None),
        ("zero_radius_on_plane", near_center[None, :], np.array([0.0]), FRUST_CROSSING),
    ]
    ok_all = True
    details = []
    for name, centers, radii, expected in cases:
        res = classify_spheres(cam, centers, radii, eps=1e-9, planes=planes)
        label = int(res.labels[0])
        if expected is None:
            ok = label != FRUST_OUTSIDE  # 巨大近球必须保留为候选
        else:
            ok = label == expected
        ok_all &= ok
        details.append(f"{name}->{label}")
    suite.check("frustum_degenerate_cases", ok_all, "; ".join(details))


def _check_batches(suite: AcceptanceSuite, art: Any, profile: str) -> None:
    scene = art.scene
    for view in sorted(scene.views, key=lambda v: v.index):
        vr = art.results[view.view_id]
        total_batch = 0
        keys = set()
        for b in vr.batches:
            assert_len = b.transforms.shape == (len(b.instance_ids), 7)
            same_key = all(
                int(scene.instances.species_id[i]) == b.species_id
                and int(scene.instances.material_id[i]) == b.material_id
                for i in b.instance_ids[: min(64, len(b.instance_ids))]
            )
            if not (assert_len and same_key):
                suite.check(f"batch_invariant_{profile}_{view.view_id}", False,
                            f"批次 {b.batch_id} 变换/分组不变量失败")
                return
            total_batch += len(b.instance_ids)
            keys.add((b.species_id, b.material_id))
        assign_ok = (vr.batch_assign.shape[0] == vr.visible_ids.size
                     and (vr.batch_assign.max(initial=-1) == len(vr.batches) - 1
                          if len(vr.batches) else vr.batch_assign.size == 0))
        suite.check(f"batch_counts_{profile}_{view.view_id}",
                    total_batch == vr.visible_ids.size and assign_ok,
                    f"批次 {len(vr.batches)}，实例合计 {total_batch} == 保留 {vr.visible_ids.size}")
        # 取舍表：unbounded 批次数 == 键数，且不大于切块批次数
        if vr.batches:
            from .batches import batch_tradeoff_table

            table = batch_tradeoff_table(scene.instances, vr.visible_ids)
            unbounded = [r for r in table if r["max_instances_per_batch"] == "unbounded"][0]
            cap8192 = [r for r in table if r["max_instances_per_batch"] == "8192"][0]
            suite.check(f"batch_tradeoff_{profile}_{view.view_id}",
                        unbounded["n_batches"] == len(keys)
                        and cap8192["n_batches"] >= unbounded["n_batches"],
                        f"键数 {len(keys)}，不切块 {unbounded['n_batches']} 批，"
                        f"cap8192 {cap8192['n_batches']} 批")


def _check_diff_files(suite: AcceptanceSuite, cfg: Config, pipeline_result: dict | None) -> None:
    out = Path(cfg.output_dir)
    allowed = {DIFF_REF_VISIBLE_CULLED, DIFF_REF_OCCLUDED_RETAINED,
               DIFF_REF_PARTIAL_CULLED}
    strict_csv = out / "diffs" / "garden_visibility_diff.csv"
    if strict_csv.exists():
        with strict_csv.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        keys = [(int(r["view_index"]), int(r["category_order"]), int(r["instance_id"]))
                for r in rows]
        sorted_ok = keys == sorted(keys)
        cats_ok = all(r["category"] in allowed for r in rows)
        n_false_cull = sum(1 for r in rows
                           if r["category"] == DIFF_REF_VISIBLE_CULLED)
        suite.check("strict_diff_csv_valid", sorted_ok and cats_ok and n_false_cull == 0,
                    f"正式管线差异清单 {len(rows)} 行，排序/类别合法，"
                    f"参考可见却被剔除={n_false_cull}（边界差异供复核）")
    naive_csv = out / "diffs" / "garden_naive_visibility_diff.csv"
    if not naive_csv.exists():
        suite.check("naive_diff_csv_exists", False, "缺少粗糙基线差异清单")
        return
    with naive_csv.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    cats = {r["category"] for r in rows}
    suite.check("naive_diff_categories_valid", cats <= allowed and cats,
                f"出现类别 {sorted(cats)}，共 {len(rows)} 条")
    keys = [(int(r["view_index"]), int(r["category_order"]), int(r["instance_id"])) for r in rows]
    suite.check("naive_diff_stable_sorted", keys == sorted(keys),
                "清单按视角/类别/实例 id 稳定排序")
    counts = {c: sum(1 for r in rows if r["category"] == c) for c in allowed}
    suite.check("naive_detects_slope_occlusion",
                counts[DIFF_REF_OCCLUDED_RETAINED] >= 500,
                f"粗糙基线保留坡地遮挡实例 {counts[DIFF_REF_OCCLUDED_RETAINED]} 条")
    suite.check("naive_detects_near_crown_cull",
                counts[DIFF_REF_VISIBLE_CULLED] + counts[DIFF_REF_PARTIAL_CULLED] >= 6,
                f"粗糙剔除误删近景/跨越实例 "
                f"{counts[DIFF_REF_VISIBLE_CULLED] + counts[DIFF_REF_PARTIAL_CULLED]} 条 "
                f"(可见 {counts[DIFF_REF_VISIBLE_CULLED]}/部分 {counts[DIFF_REF_PARTIAL_CULLED]})")
    # 差异位置地图存在
    diff_maps = list((out / "maps" / "naive_garden").glob("*_naive_diff.png")) if \
        (out / "maps" / "naive_garden").exists() else []
    suite.check("naive_diff_maps", len(diff_maps) >= 1, f"差异位置图 {len(diff_maps)} 张")


def _ensure_incremental_report(suite: AcceptanceSuite, cfg: Config,
                                pipeline_result: dict | None) -> dict | None:
    path = Path(cfg.output_dir) / "reports" / "incremental_equivalence.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    if pipeline_result and pipeline_result.get("incremental"):
        return pipeline_result["incremental"]
    print("  （未发现增量报告，独立补跑增量演示）")
    from .pipeline import run_incremental_demo

    return run_incremental_demo(cfg)


def _check_incremental(suite: AcceptanceSuite, inc: dict) -> None:
    b = inc["stage_B_camera"]
    c = inc["stage_C_occluder"]
    expected = b.get("expected_affected", ["g_v00"])
    suite.check("incremental_camera_affected_exact",
                b["affected_exact"] and b["affected_views"] == expected,
                f"相机 {b.get('changed_view', expected)} 改动仅影响 {b['affected_views']}")
    suite.check("incremental_camera_equals_full", b["equivalent_to_full"],
                "相机改动后增量结果与全新全量逐视角集合一致", data=b["per_view"])
    suite.check("incremental_occluder_equals_full", c["equivalent_to_full"],
                "遮挡体移动缩放后增量结果与全新全量逐视角集合一致", data=c["per_view"])
    suite.check("incremental_occluder_impact_subset", c["affected_is_subset"],
                f"墙体重算视角 {c['affected_views']}（共 {c['n_views']} 视角）")
    # 被影响集合必须确实覆盖所有发生变化的视角：等价性已证明；再核对原因非空
    suite.check("incremental_impact_reasons_recorded",
                all(c["reasons"].get(v) for v in c["affected_views"]),
                "每个受影响视角都有可解释的判定原因")


def _check_snapshot_guards(suite: AcceptanceSuite, inc: dict) -> None:
    vc = inc.get("snapshot_version_check", {})
    suite.check("snapshot_stale_occluder_rejected",
                vc.get("stale_occ_rejected") is True,
                vc.get("stale_occ_message", "")[:160])
    suite.check("snapshot_current_accepted", vc.get("fresh_current_accepted") is True,
                "新版本快照通过校验可加载")
    suite.check("snapshot_viewset_change_detected",
                vc.get("viewset_change_rejected") is True,
                "相机路径变化后旧视角集合标识被识别")
    suite.check("snapshot_previous_retained", vc.get("previous_snapshots_retained") is True,
                "三轮快照 A/B/C 均持久保留用于比较")
    comp_files = [
        Path(inc["camera_path_comparison"]["file"]),
        Path(inc["occluder_change_comparison"]["file"]),
    ]
    suite.check("snapshot_comparison_files", all(p.exists() for p in comp_files),
                "相机路径/遮挡体两轮比较 JSON 已写出")
