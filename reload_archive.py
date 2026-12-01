"""重新读取批次档案并复算归属判决与异常标记的独立入口。"""
from __future__ import annotations

import argparse
import json

from wafer_gmm.archive import load_archive, verify_archive
from wafer_gmm.config import load_config


def main() -> None:
    parser = argparse.ArgumentParser(description="重读批次档案并复算核对")
    parser.add_argument("--config", default="config/default_config.json")
    parser.add_argument("--archive", default=None,
                        help="档案目录，默认取配置 archive.dir")
    args = parser.parse_args()

    cfg = load_config(args.config)
    archive_dir = args.archive or cfg.get("archive", "dir")
    arrays, payload = load_archive(archive_dir)
    report = verify_archive(archive_dir, cfg)

    print(f"档案目录: {archive_dir}")
    print(f"批次: {payload['batch_id']}  晶圆数: {len(payload['wafer_ids'])}")
    print(f"选择成分数: {payload['component_selection']['selected_k']}")
    print(f"参考实现成分数: {payload['reference_selected_k']}")
    print(f"独立复核一致: {payload['reference_cross_check']['consistent']}")
    print(f"异常晶圆数: {len(payload['anomalies'])}")
    print("重读复算结果:")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
