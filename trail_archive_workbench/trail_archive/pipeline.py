"""处理台命令行入口：generate / process / report / review / reviews / search /
dashboard / show / verify / all。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import numpy as np

from . import GENERATOR_SEED, __version__
from .config import (
    EXEMPLAR_JSON_PATH,
    MANIFEST_PATH,
    PAPER_REF_PATH,
    ROOT,
    SEARCH_MANIFEST,
    ensure_dirs,
)
from .crossing import analyze_crossing, colorize_direction
from .dashboard import build_dashboard
from .errors import E_SCHEMA, WorkbenchError, require_fields, require_page_ref
from .imaging import (
    load_mask,
    load_rgb,
    read_json,
    save_mask,
    save_rgb,
    save_gray,
    write_json,
    close_mask,
)
from .background import repair_background
from .reconstruct import reconstruct_text
from .report import build_error_report, write_global_error_list
from .review import (
    add_verdict,
    build_search_manifest,
    rebuild_ledger,
    sorted_verdicts,
)
from .segment import segment_page
from .store import current_version, iter_page_reports, page_dir, register_run
from .synthetic import generate_all


# ---------------------------------------------------------------- 清单

def load_manifest(path: str | Path = MANIFEST_PATH) -> dict[str, Any]:
    path = Path(path)
    try:
        data = read_json(path)
    except Exception as exc:  # JSON 损坏/缺失
        raise WorkbenchError(E_SCHEMA, f"清单 JSON 无法解析: {exc}", field_path="manifest", path=path) from exc
    require_fields(data, ["schema_version", "pages"], path_prefix="manifest", source=path)
    pages = data["pages"]
    if not isinstance(pages, list) or not pages:
        raise WorkbenchError(E_SCHEMA, "manifest.pages 必须是非空数组",
                             field_path="manifest.pages", path=path)
    for i, entry in enumerate(pages):
        require_page_ref(entry, index=i, source=path)
        require_fields(entry, ["dir", "scan"], page_id=entry.get("page_id"),
                        path_prefix=f"manifest.pages[{i}]", source=path)
    return data


def sample_dir_of(entry: dict[str, Any]) -> Path:
    return ROOT / entry["dir"]


# ---------------------------------------------------------------- 单页处理

def _assignment_color(assignment: np.ndarray) -> np.ndarray:
    h, w = assignment.shape
    color = np.full((h, w, 3), 255, dtype=np.uint8)
    color[assignment == 1] = (24, 22, 20)      # 判文字：黑
    color[assignment == 2] = (198, 40, 34)     # 判印章：朱红
    return color


def process_page(entry: dict[str, Any]) -> dict[str, Any]:
    page_id = entry["page_id"]
    sdir = sample_dir_of(entry)
    meta_path = sdir / entry.get("meta", "meta.json")
    meta = read_json(meta_path)
    require_fields(meta, ["page_id", "schema_version", "seed", "paths"],
                   page_id=page_id, path_prefix="meta", source=meta_path)
    if meta["page_id"] != page_id:
        raise WorkbenchError(E_SCHEMA,
                             f"meta.page_id={meta['page_id']} 与清单 page_id={page_id} 不一致",
                             page_id=page_id, field_path="meta.page_id", path=meta_path)

    scan = load_rgb(sdir / entry["scan"], page_id=page_id, field_path="scan")
    crease = load_mask(sdir / meta["paths"].get("crease_gt", "crease_gt.png"),
                       page_id=page_id, field_path="crease_gt")
    paper_ref = load_rgb(PAPER_REF_PATH, page_id=page_id, field_path="assets.paper_texture_ref")

    seg = segment_page(scan, page_id=page_id)
    seal_final = close_mask(seg.seal_mask_init, radius=2)

    crossing = analyze_crossing(scan, seg, EXEMPLAR_JSON_PATH, seed=int(meta["seed"]))
    recon = reconstruct_text(scan, seg, crossing, seed=int(meta["seed"]))
    bg = repair_background(scan, seal_final, crease, paper_ref, seed=int(meta["seed"]))

    n = current_version(page_id) + 1
    pdir = page_dir(page_id)
    artifacts: dict[str, Path] = {}

    def save(name: str, arr: np.ndarray, *, mask: bool = False, label: bool = False) -> Path:
        sub, fname = name.split("/", 1)
        path = pdir / sub / f"{fname}_v{n}.png"
        if mask:
            save_mask(path, arr)
        elif label:
            save_gray(path, arr)
        else:
            save_rgb(path, arr)
        artifacts[name] = path
        return path

    save("masks/seal_mask_init", seg.seal_mask_init, mask=True)
    save("masks/text_mask_init", seg.text_mask_init, mask=True)
    save("masks/seal_mask", seal_final, mask=True)
    save("masks/text_mask", recon.text_mask, mask=True)
    save("masks/cross_assignment", crossing.assignment, label=True)
    save("masks/cross_assignment_color", _assignment_color(crossing.assignment))
    save("masks/direction_field", colorize_direction(crossing.dir_angle, crossing.dir_coh))
    voucher = np.full_like(scan, 255)
    voucher[seal_final] = scan[seal_final]
    save("layers/seal_layer", voucher)
    save("layers/text_reconstructed", recon.text_image)
    from PIL import Image as _PILImage

    rgba_arr = np.asarray(recon.text_rgba.convert("RGBA"), dtype=np.uint8)
    rgba_path = pdir / "layers" / f"text_layer_rgba_v{n}.png"
    _PILImage.fromarray(rgba_arr, mode="RGBA").save(rgba_path)
    artifacts["layers/text_layer_rgba"] = pdir / "layers" / f"text_layer_rgba_v{n}.png"
    save("layers/background", bg.background)

    lab_path = pdir / "stats" / f"lab_stats_v{n}.json"
    write_json(lab_path, seg.stats)
    artifacts["stats/lab_stats"] = lab_path
    bg_path = pdir / "stats" / f"background_stats_v{n}.json"
    write_json(bg_path, bg.stats)
    artifacts["stats/background_stats"] = bg_path
    dec_path = pdir / "decisions" / f"crossing_decisions_v{n}.json"
    write_json(dec_path, {"page_id": page_id, "version": f"v{n}",
                          "stats": crossing.stats, "tracks": crossing.tracks})
    artifacts["decisions/crossing_decisions"] = dec_path

    report = build_error_report(
        page_id=page_id,
        scenario=meta.get("scenario", entry.get("scenario", "")),
        version=n,
        seg_stats=seg.stats,
        cross_stats=crossing.stats,
        recon_metrics=recon.metrics,
        bg_stats=bg.stats,
    )
    report_path = pdir / "reports" / f"error_report_v{n}.json"
    write_json(report_path, report)
    artifacts["reports/error_report"] = report_path

    register_run(page_id, params={
        "tool_version": __version__,
        "seed": int(meta["seed"]),
        "lab_hue_bins": 36, "lab_sat_bins": 24,
        "segmentation": "Lab hue-sat 2D hist + L Gaussian; gradient-aware relaxation",
        "crossing": "exemplar direction bank + two-side continuity ribbon assignment",
        "reconstruction": "direction-field ribbon interpolation with measured width",
        "background": "reference block matching + red-black SOR Poisson texture repair",
    }, artifacts=artifacts)
    return report


def cmd_process(args: argparse.Namespace) -> int:
    manifest = load_manifest()
    entries = manifest["pages"]
    if args.page:
        entries = [e for e in entries if e["page_id"] == args.page]
        if not entries:
            raise WorkbenchError(E_SCHEMA, f"清单中找不到页面 {args.page}", page_id=args.page,
                                 field_path="manifest.pages[*].page_id")
    reports = []
    for entry in entries:
        print(f"[process] {entry['page_id']} ...")
        report = process_page(entry)
        reports.append(report)
        flag = "需复核" if report["review_required"] else "通过"
        codes = ",".join(t["code"] for t in report["review_triggers"]) or "-"
        m = report["metrics"]
        print(f"  -> {report['mask_version']} {flag} triggers=[{codes}] "
              f"sealIoU-input-cov={m['seal_coverage']:.4f} textCov={m['text_coverage']:.4f} "
              f"breaks={m['reconstructed_break_count']} deleted={m['suspected_deleted_strokes']} "
              f"redRes={m['bg_red_residual_mean']:.2f}")
    all_reports = iter_page_reports()
    csv_path, json_path = write_global_error_list(all_reports)
    dashboard = build_dashboard()
    print(f"[process] 误差清单 -> {csv_path}")
    print(f"[process] 仪表盘 -> {dashboard}")
    return 0


def cmd_report(_args: argparse.Namespace) -> int:
    reports = iter_page_reports()
    if not reports:
        print("暂无处理报告，请先运行 process。")
        return 1
    csv_path, json_path = write_global_error_list(reports)
    dash = build_dashboard()
    print(f"[report] {len(reports)} 页 -> {csv_path}")
    for r in reports:
        print(f"  {r['page_id']:<28} {r['mask_version']} "
              f"{'REVIEW' if r['review_required'] else 'OK    '} "
              f"{';'.join(t['code'] for t in r['review_triggers']) or '-'}")
    print(f"[report] 仪表盘 -> {dash}")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    verdict = add_verdict(args.page, args.decision, args.reviewer, args.reason, version=args.version)
    print(f"[review] 已记录 {verdict['verdict_id']}: {args.page} {args.decision} "
          f"绑定 {verdict['mask_version']} by {args.reviewer}")
    manifest = build_search_manifest()
    print(f"[review] 检索库准入: 采信 {manifest['admitted_page_ids']}")
    print(f"[review] 台账 -> ../review/review_ledger.md")
    build_dashboard()
    return 0


def cmd_reviews(_args: argparse.Namespace) -> int:
    result = rebuild_ledger()
    for v in sorted_verdicts():
        print(f"{v['verdict_id']}  {v['page_id']:<28} {v['mask_version']}  "
              f"{v['decision']:<6} {v['reviewer']}  {v['created_at']}")
    print(f"[reviews] 共 {result['count']} 条，台账已刷新 -> {result['path']}")
    return 0


def cmd_search(_args: argparse.Namespace) -> int:
    manifest = build_search_manifest()
    print("[search] 检索库清单 ->", SEARCH_MANIFEST)
    for e in manifest["pages"]:
        print(f"  {e['page_id']:<28} admitted={e['search_admitted']!s:<5} {e['admission_status']}")
    build_dashboard()
    return 0


def cmd_dashboard(_args: argparse.Namespace) -> int:
    path = build_dashboard()
    print(f"[dashboard] -> {path}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    pid = args.page
    reg = read_json(page_dir(pid) / "mask_versions.json") if (page_dir(pid) / "mask_versions.json").exists() else None
    if reg is None:
        print(f"页面 {pid} 暂无处理产物。")
        return 1
    n = reg["current_version"]
    report = read_json(page_dir(pid) / "reports" / f"error_report_v{n}.json")
    print(f"页面 {pid} | 场景 {report.get('scenario')} | 当前版本 v{n}")
    print(f"  复核: {'需要' if report['review_required'] else '不需要'}")
    for t in report["review_triggers"]:
        print(f"  - [{t['code']}] {t['message']}")
    for k, v in report["metrics"].items():
        if not isinstance(v, (list, dict)):
            print(f"  {k}: {v}")
    print("  产物:")
    for name in ("scan 源图在 data/samples/" + pid + "/scan.png",):
        print("   ", name)
    for sub in ("masks", "layers", "stats", "decisions", "reports"):
        d = page_dir(pid) / sub
        files = sorted(p.name for p in d.glob(f"*v{n}*"))
        for f in files:
            print(f"    output/pages/{pid}/{sub}/{f}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from .verify import run_acceptance

    report = run_acceptance(core_only=bool(getattr(args, "core", False)))
    print(report["summary_md"])
    return 0 if report["passed"] else 2


def cmd_all(args: argparse.Namespace) -> int:
    ensure_dirs()
    gen = generate_all(seed=args.seed)
    print(f"[all] 生成 {gen['page_count']} 页")
    proc_args = argparse.Namespace(page=None)
    cmd_process(proc_args)
    cmd_report(argparse.Namespace())
    cmd_verify(argparse.Namespace())
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trail_archive", description="步道维护档案分层归档处理台")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成固定种子样本与真值")
    p_gen.add_argument("--seed", type=int, default=GENERATOR_SEED)
    p_gen.add_argument("--only", nargs="*", default=None)
    p_gen.set_defaults(func=lambda a: (generate_all(seed=a.seed, only=a.only), 0)[1])

    p_proc = sub.add_parser("process", help="执行分层处理与误差报告")
    p_proc.add_argument("--page", default=None)
    p_proc.set_defaults(func=cmd_process)

    p_rep = sub.add_parser("report", help="汇总分离误差清单与仪表盘")
    p_rep.set_defaults(func=cmd_report)

    p_rev = sub.add_parser("review", help="登记人工复核裁决（绑定掩膜版本）")
    p_rev.add_argument("page")
    p_rev.add_argument("--decision", required=True, choices=["accept", "reject"])
    p_rev.add_argument("--reviewer", required=True)
    p_rev.add_argument("--reason", required=True)
    p_rev.add_argument("--version", type=int, default=None)
    p_rev.set_defaults(func=cmd_review)

    p_revs = sub.add_parser("reviews", help="查看稳定排序的裁决台账")
    p_revs.set_defaults(func=cmd_reviews)

    p_search = sub.add_parser("search", help="构建检索库准入清单与底稿副本")
    p_search.set_defaults(func=cmd_search)

    p_dash = sub.add_parser("dashboard", help="生成 HTML 回看台")
    p_dash.set_defaults(func=cmd_dashboard)

    p_show = sub.add_parser("show", help="按页回看产物与指标")
    p_show.add_argument("page")
    p_show.set_defaults(func=cmd_show)

    p_ver = sub.add_parser("verify", help="真值核对与验收检查（含 E_DECODE/E_SCHEMA 自检）")
    p_ver.add_argument("--core", action="store_true", help="仅核对指标与错误码，跳过裁决工作流检查")
    p_ver.set_defaults(func=cmd_verify)

    p_all = sub.add_parser("all", help="生成→处理→清单→验收 一键运行")
    p_all.add_argument("--seed", type=int, default=GENERATOR_SEED)
    p_all.set_defaults(func=cmd_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except WorkbenchError as exc:
        print(f"[ERROR {exc.code}] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
