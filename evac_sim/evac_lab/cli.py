"""Local entry point: generate / run / revise / diagnose."""

import argparse
import json
import os
import sys

from .diagnostics import cell_detail, conflict_view, load_round, worker_detail
from .engine import Engine, consistency_check
from .errors import SimError
from .generator import generate_scenario
from .loader import load_scenario_file


def _print_round(rec):
    print(f"== round {rec['round']} ({rec['label']}) ==")
    for a in rec["assignments"]:
        tiers = ",".join(f"{k}:{v}" for k, v in a["tiers"].items())
        print(f"  ASSIGN {a['worker']:>4} -> {tuple(a['cell'])} "
              f"score={a['score']:.2f} crouch={'yes' if a['crouch'] else 'no'} "
              f"tiers={{{tiers}}}")
    for m in rec["move_orders"]:
        print(f"  MOVE   {m['worker']:>4} {tuple(m['from'])} -> {tuple(m['to'])}")
    v = rec["visitor_order"]
    print(f"  VISITOR {tuple(v['from'])} -> {tuple(v['to'])}")
    for c in rec["conflicts"]:
        extra = c.get("workers") or c.get("threats")
        print(f"  CONFLICT {c['type']} cell={tuple(c['cell'])} involved={extra}")
    for a in rec["arbitration"]:
        print(f"  ARBITRATE {a['rule']} {a.get('conflict', 'tie')} "
              f"cell={a.get('cell', '-')}")
    for r in rec["rejected"]:
        print(f"  REJECT {r['worker']} cell={tuple(r['cell'])} "
              f"reason={r['reason']}")
    cs = rec["constraints"]
    print(f"  CONSTRAINTS escort={cs['escort']} no_overlap={cs['no_overlap']} "
          f"visitor_at_goal={cs['visitor_at_goal']}")


def _cmd_generate(args):
    data = generate_scenario(seed=args.seed)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(f"scenario written to {args.out} (seed={args.seed})")
    return 0


def _cmd_run(args):
    sc = load_scenario_file(args.scenario)
    eng = Engine(sc, args.store)
    report = eng.run(args.rounds, resume=args.resume)
    for rec in report["rounds"]:
        _print_round(rec)
    if not report["rounds"]:
        print("no new rounds (already finished or resume beyond requested range)")
    return 0


def _cmd_revise(args):
    with open(args.scenario, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    revision = {}
    if args.worker_move:
        wid, mv = args.worker_move.split("=")
        revision["worker_move"] = (wid, int(mv))
    if args.threat_pos:
        tid, xy = args.threat_pos.split("=")
        x, y = xy.split(",")
        revision["threat_pos"] = (tid, (int(x), int(y)))
    if not revision:
        raise SimError(detail="revise needs --worker-move and/or --threat-pos")
    rep = consistency_check(data, revision, args.rounds, args.store)
    print(f"affected workers: {rep['affected_workers']}")
    print(f"rounds compared : {rep['rounds_compared']}")
    if rep["consistent"]:
        print("CONSISTENT: partial recompute matches full recompute "
              "for every worker and every round")
    else:
        print("INCONSISTENT:")
        for d in rep["diffs"]:
            print(f"  {d}")
    return 0 if rep["consistent"] else 1


def _cmd_diagnose(args):
    rec = load_round(args.store, args.round)
    if args.cell:
        x, y = (int(v) for v in args.cell.split(","))
        print(json.dumps(cell_detail(rec, x, y), ensure_ascii=False, indent=1))
    elif args.worker:
        print(json.dumps(worker_detail(rec, args.worker),
                         ensure_ascii=False, indent=1))
    else:
        print(json.dumps(conflict_view(rec), ensure_ascii=False, indent=1))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="evac_lab",
                                description="offline evacuation drill kernel")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="generate deterministic scenario file")
    g.add_argument("--seed", type=int, default=42)
    g.add_argument("--out", required=True)
    g.set_defaults(fn=_cmd_generate)

    r = sub.add_parser("run", help="run rounds and persist records")
    r.add_argument("--scenario", required=True)
    r.add_argument("--store", required=True)
    r.add_argument("--rounds", type=int, default=15)
    r.add_argument("--resume", action="store_true",
                   help="continue from the latest stored round record")
    r.set_defaults(fn=_cmd_run)

    v = sub.add_parser("revise", help="incremental vs full recompute check")
    v.add_argument("--scenario", required=True)
    v.add_argument("--store", required=True)
    v.add_argument("--rounds", type=int, default=15)
    v.add_argument("--worker-move", metavar="WID=MOVE")
    v.add_argument("--threat-pos", metavar="TID=X,Y")
    v.set_defaults(fn=_cmd_revise)

    d = sub.add_parser("diagnose", help="query stored diagnostics")
    d.add_argument("--store", required=True)
    d.add_argument("--round", type=int, default=None)
    d.add_argument("--worker", default=None)
    d.add_argument("--cell", default=None, metavar="X,Y")
    d.set_defaults(fn=_cmd_diagnose)

    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except SimError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
