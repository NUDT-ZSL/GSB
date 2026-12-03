#!/usr/bin/env python3
"""Cave survey AO toolkit - local command entry point.

Examples:
  python run_cave.py generate                 # deterministic dataset -> data/generated
  python run_cave.py bootstrap                 # run all sessions + commit SQLite
  python run_cave.py run --sid st03_closeup    # single session pipeline + cache
  python run_cave.py ascii --sid st03_closeup  # headless ASCII diagnostic
  python run_cave.py verify                    # full acceptance checks
  python run_cave.py serve                     # Flask interactive view
  python run_cave.py db-info                  # SQLite station contents
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cave_survey.config import DEFAULT_DATA_DIR, DEFAULT_DB_PATH, DEFAULT_RUN_DIR, Config
from cave_survey.generator import generate_dataset, load_dataset_from_dir, write_dataset
from cave_survey.pipeline import SESSION_REGISTRY, run_session, save_run_cache, splice_plane_for_camera
from cave_survey.storage import CommittedVersionError, StationOrderError, StationStore


def make_cfg(args: argparse.Namespace) -> Config:
    base = Config().to_dict()
    if getattr(args, "samples", None):
        base["samples"] = int(args.samples)
    if getattr(args, "steps", None):
        base["steps"] = int(args.steps)
    if getattr(args, "radius", None):
        base["radius"] = float(args.radius)
    if getattr(args, "seed", None):
        base["seed"] = int(args.seed)
    return Config(**base)


def get_dataset(args: argparse.Namespace, cfg: Config, *, write_if_missing: bool = False):
    data_dir = getattr(args, "data_dir", None) or DEFAULT_DATA_DIR
    if os.path.exists(os.path.join(data_dir, "vertices.npy")):
        return load_dataset_from_dir(data_dir, cfg)
    ds = generate_dataset(cfg)
    if write_if_missing:
        write_dataset(ds, data_dir)
        print(f"[generate] deterministic dataset written to {data_dir}")
    return ds


def cmd_generate(args: argparse.Namespace) -> int:
    cfg = make_cfg(args)
    out = args.out or DEFAULT_DATA_DIR
    ds = generate_dataset(cfg)
    paths = write_dataset(ds, out)
    print(f"[generate] seed={cfg.seed} vertices={len(ds.vertices)} faces={len(ds.faces)} "
          f"cells={len(ds.cell_map)} points={len(ds.points)} probes={len(ds.truth)}")
    print(f"[generate] output directory: {out}")
    for key, path in paths.items():
        print(f"  - {key}: {path}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = make_cfg(args)
    ds = get_dataset(args, cfg, write_if_missing=True)
    sid = args.sid
    if sid not in SESSION_REGISTRY:
        print(f"[run] unknown --sid {sid}; choose from: {list(SESSION_REGISTRY)}", file=sys.stderr)
        return 2
    print(f"[run] session={sid} samples={cfg.samples} steps={cfg.steps} radius={cfg.radius}")
    res = run_session(ds, sid, cfg)
    cache_path = save_run_cache(res, args.run_dir or DEFAULT_RUN_DIR)
    print(f"[run] cache: {cache_path}")
    for row in res.truth_rows:
        flag = "OK " if row["within_tolerance"] else "BAD"
        print(f"  [{flag}] {row['id']:16s} pix={row['pixel']} expect={row['expected_ao']:.3f} "
              f"est={row['estimated_ao_raw']:.3f} dev={row['deviation_raw']:.3f}")
    bc = res.reports["boundary_consistency"]
    for key, check in bc.items():
        if isinstance(check, dict):
            print(f"  [boundary] {key:8s} matched={check.get('matched')} "
                  f"median_dist_px={check.get('anchor_median_dist_px')}")
    if args.commit:
        store = StationStore(args.db or DEFAULT_DB_PATH)
        cam = res.camera
        try:
            info = store.commit_result(
                station_id=cam.station_id,
                view=sid,
                seq=cam.seq,
                direction=cam.direction,
                section_orientation=cam.section_orientation,
                splice_plane=splice_plane_for_camera(cam),
                seed=cfg.seed,
                maps=res.maps_for_storage(),
                meta=res.reports,
                affected={"source": "full_run", "sid": sid},
            )
            print(f"[run] committed to SQLite: {info}")
        except (CommittedVersionError, StationOrderError) as exc:
            print(f"[run] REFUSED: {exc}", file=sys.stderr)
            store.close()
            return 3
        store.close()
    return 0 if res.reports["truth_all_pass"] else 1


def cmd_bootstrap(args: argparse.Namespace) -> int:
    cfg = make_cfg(args)
    data_dir = args.data_dir or DEFAULT_DATA_DIR
    ds = get_dataset(args, cfg, write_if_missing=True)
    db_path = args.db or DEFAULT_DB_PATH
    store = StationStore(db_path)
    print(f"[bootstrap] database: {db_path}")
    failures = 0
    for sid in SESSION_REGISTRY:
        print(f"[bootstrap] === {sid} ===")
        res = run_session(ds, sid, cfg)
        save_run_cache(res, args.run_dir or DEFAULT_RUN_DIR)
        cam = res.camera
        try:
            store.commit_result(
                station_id=cam.station_id, view=sid, seq=cam.seq,
                direction=cam.direction, section_orientation=cam.section_orientation,
                splice_plane=splice_plane_for_camera(cam), seed=cfg.seed,
                maps=res.maps_for_storage(), meta=res.reports,
                affected={"source": "bootstrap", "sid": sid},
            )
            print(f"  committed {cam.station_id}/{sid}")
        except CommittedVersionError:
            print(f"  already committed; keeping existing version (no overwrite)")
        except StationOrderError as exc:
            print(f"  ORDER ERROR: {exc}", file=sys.stderr)
            failures += 1
        for row in res.truth_rows:
            if not row["within_tolerance"]:
                failures += 1
                print(f"  TRUTH FAIL {row['id']} dev={row['deviation_raw']}")
    print(f"[bootstrap] done; db fingerprint={store.db_fingerprint()}")
    store.close()
    return 1 if failures else 0


def cmd_ascii(args: argparse.Namespace) -> int:
    from cave_survey.ascii_view import render_from_cache_bundle
    from cave_survey.pipeline import load_run_cache

    bundle = load_run_cache(args.sid, args.run_dir or DEFAULT_RUN_DIR)
    if bundle is None:
        print(f"[ascii] no cache for {args.sid}; run `python run_cave.py run --sid {args.sid}` first",
              file=sys.stderr)
        return 2
    text = render_from_cache_bundle(bundle, width=args.width)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        print(f"[ascii] written to {args.out} ({len(text)} chars)")
    else:
        print(text)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from cave_survey.verify import run_acceptance

    if args.quick and not args.samples:
        cfg = Config(samples=56, steps=12)
    else:
        cfg = make_cfg(args)
    report = run_acceptance(cfg=cfg, verbose=True, quick=args.quick)
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs", "acceptance_report.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    print(f"\n[verify] report -> {out_path}")
    print(f"[verify] OVERALL: {'PASS' if report['ok'] else 'FAIL'} "
          f"({sum(1 for c in report['checks'].values() if c.get('ok'))}/{len(report['checks'])} checks)")
    return 0 if report["ok"] else 1


def cmd_serve(args: argparse.Namespace) -> int:
    from cave_survey.web import create_app
    from cave_survey.pipeline import load_run_cache

    run_dir = args.run_dir or DEFAULT_RUN_DIR
    missing = [sid for sid in SESSION_REGISTRY if load_run_cache(sid, run_dir) is None]
    if missing and not args.no_bootstrap:
        print(f"[serve] missing caches {missing}; running bootstrap first (one-time)")
        bargs = argparse.Namespace(data_dir=DEFAULT_DATA_DIR, db=args.db or DEFAULT_DB_PATH,
                                  run_dir=run_dir, samples=args.samples, steps=args.steps,
                                  radius=None, seed=None)
        rc = cmd_bootstrap(bargs)
        if rc != 0:
            print("[serve] bootstrap reported issues; starting anyway", file=sys.stderr)
    app = create_app(run_dir=run_dir, db_path=args.db or DEFAULT_DB_PATH)
    print(f"[serve] diagnostic view: http://{args.host}:{args.port}/")
    app.run(host=args.host, port=args.port, threaded=True)
    return 0


def cmd_db_info(args: argparse.Namespace) -> int:
    store = StationStore(args.db or DEFAULT_DB_PATH)
    print(f"database: {store.db_path}")
    print("fingerprint:", store.db_fingerprint())
    for station in store.list_stations():
        print(f"  station {station['station_id']} seq={station['seq']} dir={station['direction']} "
              f"created={station['created_at']}")
    for result in store.list_results():
        print(f"  result {result['station_id']}/{result['view']} {result['width']}x{result['height']} "
              f"committed={result['committed_at']} ao_bytes={result['ao_bytes']}")
    store.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Cave survey AO diagnostic toolkit")
    parser.add_argument("--seed", type=int, default=None, help="override fixed seed")
    parser.add_argument("--samples", type=int, default=None, help="hemisphere samples")
    parser.add_argument("--steps", type=int, default=None, help="march steps per direction")
    parser.add_argument("--radius", type=float, default=None, help="AO radius (m)")
    parser.add_argument("--data-dir", default=None, help="generated dataset directory")
    parser.add_argument("--run-dir", default=None, help="run cache directory")
    parser.add_argument("--db", default=None, help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="generate deterministic dataset")
    p_gen.add_argument("--out", default=None)
    p_gen.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="run one session")
    p_run.add_argument("--sid", default="st03_closeup", choices=list(SESSION_REGISTRY))
    p_run.add_argument("--commit", action="store_true", help="commit result to SQLite")
    p_run.set_defaults(func=cmd_run)

    p_boot = sub.add_parser("bootstrap", help="run all sessions and commit stations")
    p_boot.set_defaults(func=cmd_bootstrap)

    p_ascii = sub.add_parser("ascii", help="print ASCII diagnostic")
    p_ascii.add_argument("--sid", default="st03_closeup", choices=list(SESSION_REGISTRY))
    p_ascii.add_argument("--width", type=int, default=100)
    p_ascii.add_argument("--out", default=None)
    p_ascii.set_defaults(func=cmd_ascii)

    p_verify = sub.add_parser("verify", help="run acceptance checks")
    p_verify.add_argument("--quick", action="store_true", help="fewer samples for fast iteration")
    p_verify.set_defaults(func=cmd_verify)

    p_serve = sub.add_parser("serve", help="start Flask diagnostic server")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8791)
    p_serve.add_argument("--no-bootstrap", action="store_true")
    p_serve.set_defaults(func=cmd_serve)

    p_db = sub.add_parser("db-info", help="show SQLite contents")
    p_db.set_defaults(func=cmd_db_info)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
