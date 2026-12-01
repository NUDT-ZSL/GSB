"""本地工作台命令行入口。

用法：
  python -m shadow_puppet.cli init-samples
  python -m shadow_puppet.cli generate --pose "抬左臂持刀亮相" --seed 7
  python -m shadow_puppet.cli demo
  python -m shadow_puppet.cli extreme
  python -m shadow_puppet.cli query --role hero --pose 左臂
"""

import argparse
import json
import os
import sys

from . import archive, pipeline, samples


def default_workdir():
    return os.getcwd()


def main(argv=None):
    parser = argparse.ArgumentParser(description="皮影姿态本地工作台")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-samples", help="构造固定种子样本")

    gen = sub.add_parser("generate", help="按姿态文本生成一张角色图")
    gen.add_argument("--pose", required=True)
    gen.add_argument("--seed", type=int, default=7)
    gen.add_argument("--workdir", default=default_workdir())

    sub.add_parser("demo", help="对样本内全部姿态文本跑端到端流程")
    sub.add_parser("extreme", help="运行人工极端角度样本核验")

    query = sub.add_parser("query", help="按角色与姿态文本检索历史记录")
    query.add_argument("--role", default="hero")
    query.add_argument("--pose", default=None)
    query.add_argument("--workdir", default=default_workdir())

    args = parser.parse_args(argv)
    workdir = getattr(args, "workdir", default_workdir())
    samples_dir = os.path.join(workdir, "samples")
    results_dir = os.path.join(workdir, "results")
    db_path = os.path.join(results_dir, "gen_records.db")

    if args.command == "init-samples":
        sample = samples.ensure_samples(samples_dir)
        print(json.dumps({
            "role_id": sample["role_id"],
            "mask_pixels": int(sample["mask"].sum()),
            "joints": len(sample["coords"]),
            "poses": sample["pose_texts"],
            "samples_dir": samples_dir,
        }, ensure_ascii=False, indent=2))
        return 0

    if args.command == "generate":
        sample = samples.ensure_samples(samples_dir)
        output = pipeline.run_once(
            sample, args.pose, args.seed, results_dir, db_path
        )
        print(json.dumps(_compact(output), ensure_ascii=False, indent=2))
        return 0 if output["status"] != "error" else 2

    if args.command == "demo":
        sample, outputs = pipeline.run_demo(workdir)
        print(json.dumps([_compact(item) for item in outputs], ensure_ascii=False, indent=2))
        return 0

    if args.command == "extreme":
        outcomes = pipeline.run_extreme(workdir)
        print(json.dumps(outcomes, ensure_ascii=False, indent=2))
        return 0

    if args.command == "query":
        connection = archive.connect(db_path)
        try:
            rows = archive.query_records(connection, role_id=args.role, pose_text=args.pose)
        finally:
            connection.close()
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    return 1


def _compact(output):
    if output.get("status") == "error":
        return output
    return {
        "run_id": output["run_id"],
        "role_id": output["role_id"],
        "pose_text": output["pose_text"],
        "seed": output["seed"],
        "status": output["status"],
        "error_code": output["error_code"],
        "content_hash": output["content_hash"],
        "score": output["scoring"]["score"],
        "recommendation": output["scoring"]["recommendation"],
        "outline": output["outline"],
        "joint_rmse": output["joints"]["rmse"],
        "misaligned": [item["joint"] for item in output["joints"]["misaligned"]],
        "oob_count": output["oob"]["count"],
        "first_oob_pixel": output["oob"]["first_pixel"],
        "image_path": output.get("image_path"),
        "report_path": output.get("report_path"),
    }


if __name__ == "__main__":
    sys.exit(main())
