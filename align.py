"""命令行入口：读取配置，执行两路时钟对齐，输出确定性同步结果文件。"""
# 用法：python3 align.py --config config.json
import argparse
import json
import os

from alignment.loader import load_sample
from alignment.pipeline import local_recompute, run


def dump_json(obj, path):
    """确定性 JSON 输出：键排序、固定缩进，同一输入逐字节一致。"""
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.write("\n")


def main():
    parser = argparse.ArgumentParser(description="排水管道两路时钟对齐")
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    args = parser.parse_args()

    with open(args.config, encoding="utf-8") as f:
        cfg = json.load(f)

    sample = load_sample(cfg["sample_dir"])
    os.makedirs(cfg["output_dir"], exist_ok=True)

    revision = cfg.get("start_time_revision")
    if revision:
        result, local = local_recompute(sample, cfg, revision)
        dump_json(local, os.path.join(cfg["output_dir"],
                                      "local_recompute.json"))
        cmp_ = local["comparison"]
        print("局部重算：比对 %d 对，分歧 %d 对，一致=%s"
              % (cmp_["compared_pairs"], cmp_["divergent_pairs"],
                 cmp_["consistent"]))
    else:
        result = run(sample, cfg)

    out_path = os.path.join(cfg["output_dir"], "sync_result.json")
    dump_json(result, out_path)

    summary = result["summary"]
    print("管段 %s：振动事件 %d，画面事件 %d，配对 %d（离群 %d）"
          % (result["segment_id"], summary["vib_event_count"],
             summary["video_event_count"], summary["pair_count"],
             summary["outlier_count"]))
    print("偏移 %.3f ms，漂移率 %.3f ppm，超差片段 %d，单调性告警 %d"
          % (summary["offset_ms"], summary["drift_ppm"],
             len(result["out_of_tolerance"]),
             len(result["monotonicity_warnings"])))
    print("结果文件：%s" % out_path)


if __name__ == "__main__":
    main()
