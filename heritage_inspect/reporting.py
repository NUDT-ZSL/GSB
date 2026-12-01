"""台账、歧义清单与分句差异报告的 JSON 写出。"""

import json
import os


def write_json(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_outputs(output_dir, pipeline_result):
    ledger_path = os.path.join(output_dir, "ledger.json")
    ambiguity_path = os.path.join(output_dir, "ambiguity_review.json")
    diff_path = os.path.join(output_dir, "segmentation_diff_report.json")
    write_json(ledger_path, pipeline_result["ledger"])
    write_json(ambiguity_path, pipeline_result["ambiguity_doc"])
    write_json(
        diff_path,
        {
            "records": pipeline_result["segmentation_reports"],
            "version_comparison": pipeline_result["compare_result"],
        },
    )
    return {
        "ledger": ledger_path,
        "ambiguity": ambiguity_path,
        "diff_report": diff_path,
    }
