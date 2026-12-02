"""命令行入口：生成场景、运行推演、验收核查、重放校验与启动本地视图。"""

from __future__ import annotations

import argparse
import json

from .database import SimulationDatabase
from .replay import replay_check
from .scene import SceneValidationError, generate_scene, load_scene_file
from .simulator import CrowdSimulator, state_hash
from .verification import verify_frames


def cmd_generate(args: argparse.Namespace) -> None:
    scene = generate_scene(seed=args.seed, n_recorders=args.agents)
    scene.save_json(args.scene)
    print(f"已生成确定性场景 seed={scene.seed} -> {args.scene}")


def cmd_run(args: argparse.Namespace) -> None:
    scene = load_scene_file(args.scene)
    simulator = CrowdSimulator(scene)
    frames = simulator.run()
    digest = state_hash(frames)
    with SimulationDatabase(args.db) as database:
        run_id = database.save_run(scene, frames, digest, label=args.label)
    print(
        f"推演完成 run_id={run_id} 帧数={len(frames)} state_hash={digest[:16]}... -> {args.db}"
    )


def cmd_verify(args: argparse.Namespace) -> None:
    scene = load_scene_file(args.scene)
    simulator = CrowdSimulator(scene)
    frames = simulator.run()
    report = verify_frames(scene, frames)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def cmd_replay(args: argparse.Namespace) -> None:
    scene = load_scene_file(args.scene)
    report = replay_check(scene)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def cmd_serve(args: argparse.Namespace) -> None:
    from .web.app import create_app

    app = create_app(db_path=args.db, default_scene_path=args.scene)
    app.run(host="127.0.0.1", port=args.port, debug=False)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="考古探方群体运动推演内核")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成固定种子场景 JSON")
    gen.add_argument("--seed", type=int, default=20261203)
    gen.add_argument("--agents", type=int, default=6)
    gen.add_argument("--scene", default="data/scene.json")
    gen.set_defaults(func=cmd_generate)

    run = sub.add_parser("run", help="运行推演并写入 SQLite")
    run.add_argument("--scene", default="data/scene.json")
    run.add_argument("--db", default="data/simulation.db")
    run.add_argument("--label", default="seed-run")
    run.set_defaults(func=cmd_run)

    verify = sub.add_parser("verify", help="执行完整验收核查")
    verify.add_argument("--scene", default="data/scene.json")
    verify.set_defaults(func=cmd_verify)

    replay = sub.add_parser("replay", help="两次独立重放并比对逐帧输出")
    replay.add_argument("--scene", default="data/scene.json")
    replay.set_defaults(func=cmd_replay)

    serve = sub.add_parser("serve", help="启动本地 Flask 俯视视图")
    serve.add_argument("--scene", default="data/scene.json")
    serve.add_argument("--db", default="data/simulation.db")
    serve.add_argument("--port", type=int, default=5000)
    serve.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except SceneValidationError as exc:
        print("场景非法，拒绝帧推进：")
        for error in exc.errors:
            print(f"- [{error['entity']}] {error['reason']}")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
