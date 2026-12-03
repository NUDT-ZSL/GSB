"""Command-line interface for generation, evaluation and acceptance."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .acceptance import load_truth, run_acceptance
from .config import DEFAULT_CONFIG, load_config
from .errors import EvalError
from .evaluation import run_evaluation
from .generator import generate_sample_data
from .reporting import write_evaluation_outputs
from .io_utils import write_json


EXIT_CODES = {
    "E_CONFIG": 2,
    "E_DATA": 3,
    "E_METRIC": 4,
    "E_ACCEPT": 5,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 main.py",
        description="动作任务检索的分层 bootstrap 评估工具",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("generate", "evaluate", "accept", "all"),
        default="evaluate",
        help="generate=生成样本; evaluate=评估; accept=评估并验收; all=生成+评估+验收",
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="配置文件路径（默认 config.json）",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="仅 generate/all 使用的覆盖种子",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="覆盖配置中的输出目录",
    )
    args = parser.parse_args(argv)

    try:
        config = _load_or_create_config(Path(args.config), args.seed)
        if args.seed is not None and args.command in {"generate", "all"}:
            config["seed"] = int(args.seed)
        if args.output_dir:
            config["output_dir"] = str(
                (Path(args.config).resolve().parent / args.output_dir).resolve()
            )

        if args.command in {"generate", "all"}:
            generation = generate_sample_data(config)
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "command": "generate",
                        "seed": generation["seed"],
                        "queries": generation["queries"],
                        "ranking_rows": generation["ranking_rows"],
                        "strategies": generation["strategies"],
                        "files": generation["files"],
                    },
                    ensure_ascii=False,
                )
            )

        if args.command in {"evaluate", "all"}:
            result = run_evaluation(config)
            paths = write_evaluation_outputs(result, config["output_dir"])
            status = result["report"]["status"]
            print(
                json.dumps(
                    {
                        "status": status,
                        "error_code": result["report"]["error_code"],
                        "summary": result["report"]["summary"],
                        "recommended_strategy": result["report"]["recommendation"][
                            "recommended_strategy"
                        ],
                        "report": paths["report_json"],
                        "markdown": paths["report_markdown"],
                    },
                    ensure_ascii=False,
                )
            )
            if status == "E_METRIC":
                return EXIT_CODES["E_METRIC"]

        if args.command in {"accept", "all"}:
            truth = load_truth(config)
            first_result = run_evaluation(config)
            second_result = run_evaluation(config)
            acceptance = run_acceptance(
                config, first_result, second_result, truth
            )
            first_result["report"]["acceptance"] = acceptance
            paths = write_evaluation_outputs(first_result, config["output_dir"])
            acceptance_path = Path(config["output_dir"]) / "acceptance.json"
            write_json(acceptance_path, acceptance)
            print(
                json.dumps(
                    {
                        "status": acceptance["status"],
                        "error_code": acceptance["error_code"],
                        "failed_checks": acceptance["failed_checks"],
                        "acceptance": str(acceptance_path),
                        "report": paths["report_json"],
                        "markdown": paths["report_markdown"],
                    },
                    ensure_ascii=False,
                )
            )
            if acceptance["status"] != "pass":
                return EXIT_CODES["E_ACCEPT"]
        return 0
    except EvalError as exc:
        print(
            json.dumps(
                {
                    "status": "error",
                    "error_code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return EXIT_CODES.get(exc.code, 1)
    except Exception as exc:
        print(
            json.dumps(
                {
                    "status": "error",
                    "error_code": "E_INTERNAL",
                    "message": str(exc),
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1


def _load_or_create_config(path: Path, seed_override: int | None) -> dict[str, Any]:
    if path.exists():
        return load_config(path)
    raw = dict(DEFAULT_CONFIG)
    raw["input"] = dict(DEFAULT_CONFIG["input"])
    if seed_override is not None:
        raw["seed"] = int(seed_override)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return load_config(path)
