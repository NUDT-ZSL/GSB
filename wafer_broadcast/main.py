"""命令行入口：生成数据 -> 双跑管线 -> 落盘 JSON 报告。"""

from __future__ import annotations

import argparse
import json
import os

from . import generate, loader, runner


def main() -> int:
    parser = argparse.ArgumentParser(description="晶圆广播复合激活离线复算")
    default_data = os.path.join(os.path.dirname(__file__), "data", "samples.json")
    default_report = os.path.join(
        os.path.dirname(__file__), "reports", "pipeline.json"
    )
    parser.add_argument("--data", default=default_data)
    parser.add_argument("--report", default=default_report)
    args = parser.parse_args()

    generate.write_descriptors(args.data)
    descriptors = loader.load_descriptors(args.data)
    bundles = [loader.materialize(desc) for desc in descriptors]

    consistency = runner.rerun_consistency(descriptors)
    os.makedirs(os.path.dirname(args.report), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "rerun_identical": consistency["identical"],
                "pipeline": consistency["first"],
            },
            fh,
            ensure_ascii=False,
            indent=2,
        )

    pipeline = consistency["first"]
    print("=== 汇总 ===")
    print(json.dumps(pipeline["summary"], ensure_ascii=False, indent=2))
    for result in pipeline["results"]:
        if result["status"] == "ok":
            check = result["gradient_check"]
            loc = check["max_error_location"]
            print(
                f"[OK] {result['sample']}: 最大误差={check['max_error']:.3e} "
                f"位置={loc['input']}{loc['index']} 环节={loc['stage']} "
                f"归约总数={result['memory_stats']['total_collapsed_elements']}"
            )
        else:
            codes = result.get("error_codes") or sorted(
                {e["code"] for e in result["errors"]}
            )
            print(f"[ABORT] {result['sample']}: {codes}")
    print("双跑逐字段一致:", consistency["identical"])
    print("报告已写入:", args.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
