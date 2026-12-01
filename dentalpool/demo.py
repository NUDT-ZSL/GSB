"""Local interactive workbench entry point (terminal REPL).

Usage:

    python -m dentalpool.demo [--manifest data/inputs_manifest.json]
                             [--runs-dir runs]

The session loads mesh + config, runs the full pipeline once and prints
pooling features, the boundary attribution report and gradient checks.
``set`` changes parameters and immediately reruns; every successful run is
persisted as a JSON record under the runs directory; ``history`` and
``compare`` support review across runs; ``selftest`` runs the acceptance
cross-checks including the E_GRAD fault drill.
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, Optional

from .config import (
    POOL_TYPES,
    load_config,
    config_from_overrides,
)
from .engine import run_pipeline
from .errors import WorkbenchError, EXIT_CODES
from .meshio import default_config_path, load_dataset
from .render import (
    render_attribution,
    render_conservation,
    render_mesh_info,
    render_pooling,
    render_run,
    render_upsample,
    render_windows,
    render_workbench_error,
)
from .report import (
    atomic_write_json,
    compare_records,
    list_run_records,
    resolve_run_ref,
    save_run_record,
)
from .verify import render_acceptance, run_acceptance

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MANIFEST = os.path.join(REPO_ROOT, "data", "inputs_manifest.json")

HELP_TEXT = """\
可用命令:
  show [all|windows|pool|attribution|upsample|grad|status]
      展示最近一次运行的各部分（默认 all）。
  config                  显示当前配置摘要。
  set <键> <值>           修改参数并立即重跑，例如:
      set window_size 6
      set stride 3
      set pool_types max,avg
      set coordinate_mode window_center   # 或 start_grid
      set tolerance 1e-10
      set fault_mode avg_zero_pad        # 演练 E_GRAD 报错 (none/avg_zero_pad/overwrite_overlap)
      set clamp_edges false
  run                     按当前参数重新运行并保存 JSON 记录。
  save [名称]             保存当前结果（可指定文件名）。
  history                 列出已保存的运行记录。
  compare <记录A> <记录B> 对比两次运行的配置摘要与校验/归属结果。
  selftest                运行独立参考核对、人造重叠 E_GRAD 与边界夹取验收。
  help                    显示本帮助；quit 退出。
"""

INT_KEYS = {"window_size", "stride", "feature_dim", "upstream_seed"}
FLOAT_KEYS = {"tolerance"}
BOOL_KEYS = {"clamp_edges"}
LIST_KEYS = {"pool_types", "pool_type_priority"}
CHOICE_KEYS = {
    "coordinate_mode": ("start_grid", "window_center"),
    "primary_pool": POOL_TYPES,
    "fault_mode": ("none", "avg_zero_pad", "overwrite_overlap"),
    "attribution_rule": ("earliest_start_then_pool_type",),
}


class DemoSession:
    def __init__(self, manifest_path: str = DEFAULT_MANIFEST,
                 runs_dir: Optional[str] = None, auto_run: bool = True):
        self.manifest_path = os.path.abspath(manifest_path)
        self.mesh, self.manifest, self.manifest_dir = load_dataset(self.manifest_path)
        cfg_path = default_config_path(self.manifest, self.manifest_dir)
        self.config = load_config(cfg_path) if cfg_path else _default_config()
        self.repo_root = os.path.dirname(self.manifest_dir)
        if runs_dir:
            self.runs_dir = os.path.abspath(runs_dir)
        else:
            self.runs_dir = os.path.join(self.repo_root, self.config.runs_dir)
        self.result = None
        self.last_error: Optional[WorkbenchError] = None
        self.last_saved_path: Optional[str] = None
        self.should_quit = False
        if auto_run:
            self.bootstrap_output = self.run(save=True)
        else:
            self.bootstrap_output = ""

    # -- running ---------------------------------------------------------
    def run(self, save: bool = True) -> str:
        try:
            self.result = run_pipeline(self.mesh, self.config)
            self.last_error = None
            if save:
                self.last_saved_path = save_run_record(self.result.record, self.runs_dir)
            else:
                self.last_saved_path = None
            text = render_run(self.result)
            if self.last_saved_path:
                text += f"\n运行记录(JSON)已保存: {self.last_saved_path}\n"
            return text
        except WorkbenchError as exc:
            self.last_error = exc
            self.result = None
            return render_workbench_error(exc) + "\n"

    # -- command dispatch ------------------------------------------------
    def handle_command(self, line: str) -> str:
        line = (line or "").strip()
        if not line:
            return ""
        parts = line.split()
        cmd = parts[0].lower()
        args = parts[1:]

        if cmd in ("quit", "exit", "q"):
            self.should_quit = True
            return "再见。"
        if cmd in ("help", "?", "h"):
            return HELP_TEXT
        if cmd == "config":
            return json.dumps(self.config.summary(), ensure_ascii=False, indent=2)
        if cmd in ("run", "rerun"):
            return self.run(save=True)
        if cmd == "show":
            return self._show(args[0] if args else "all")
        if cmd == "set":
            return self._set(args)
        if cmd == "save":
            return self._save(args[0] if args else None)
        if cmd == "history":
            return self._history()
        if cmd == "compare":
            return self._compare(args)
        if cmd in ("selftest", "verify", "check"):
            report = run_acceptance()
            return render_acceptance(report)
        return f"未知命令 {cmd!r}，输入 help 查看可用命令。"

    def _show(self, section: str) -> str:
        if self.result is None:
            self.run(save=False)
        if self.result is None:
            return "当前没有成功运行的结果，请先修正参数后执行 run。"
        record = self.result.record
        section = section.lower()
        if section in ("all", "full"):
            return render_run(self.result)
        if section == "windows":
            return render_windows(record)
        if section == "pool":
            return render_pooling(record)
        if section == "attribution" or section == "attr":
            return render_attribution(record)
        if section == "upsample" or section == "up":
            return render_upsample(record)
        if section in ("grad", "gradient", "gradients"):
            return render_conservation(record)
        if section == "status":
            return json.dumps(record["checks_summary"], ensure_ascii=False, indent=2)
        return f"未知展示段 {section!r}，可选 all/windows/pool/attribution/upsample/grad/status"

    def _set(self, args: List[str]) -> str:
        if len(args) < 2:
            return "用法: set <键> <值>，例如 set window_size 6"
        key = args[0]
        raw_value = " ".join(args[1:]).strip()
        try:
            overrides = self._coerce(key, raw_value)
            self.config = config_from_overrides(self.config, overrides)
        except WorkbenchError as exc:
            return render_workbench_error(exc)
        output = f"参数已更新: {key} = {self.config.summary().get(key, self._summary_lookup(key))}\n"
        output += self.run(save=True)
        return output

    def _summary_lookup(self, key: str) -> Any:
        summary = self.config.summary()
        if key in summary:
            return summary[key]
        if key in ("coordinate_mode", "clamp_edges"):
            return summary["upsample"].get(key)
        if key in ("pool_type_priority", "attribution_rule"):
            return summary["attribution"].get(key)
        return getattr(self.config, key, None)

    @staticmethod
    def _coerce(key: str, raw: str) -> Dict[str, Any]:
        if key in INT_KEYS:
            if raw.lower() in ("none", "null", "-"):
                return {key: None}
            try:
                return {key: int(raw)}
            except ValueError as exc:
                from .errors import ConfigError

                raise ConfigError(f"`{key}` 需要整数，收到 {raw!r}",
                                  {"field": key, "value": raw}) from exc
        if key in FLOAT_KEYS:
            try:
                return {key: float(raw)}
            except ValueError as exc:
                from .errors import ConfigError

                raise ConfigError(f"`{key}` 需要数值，收到 {raw!r}",
                                  {"field": key, "value": raw}) from exc
        if key in BOOL_KEYS:
            if raw.lower() in ("true", "1", "yes", "on"):
                return {key: True}
            if raw.lower() in ("false", "0", "no", "off"):
                return {key: False}
            from .errors import ConfigError

            raise ConfigError(f"`{key}` 需要 true/false，收到 {raw!r}",
                              {"field": key, "value": raw})
        if key in LIST_KEYS:
            values = [item.strip() for item in raw.replace(" ", ",").split(",") if item.strip()]
            return {key: values}
        if key in CHOICE_KEYS:
            allowed = CHOICE_KEYS[key]
            if raw not in allowed:
                from .errors import ConfigError

                raise ConfigError(
                    f"`{key}` 只能取 {allowed}，收到 {raw!r}",
                    {"field": key, "value": raw, "allowed": allowed},
                )
            return {key: raw}
        from .errors import ConfigError

        raise ConfigError(
            f"未知配置键 {key!r}；可修改: {sorted(INT_KEYS | FLOAT_KEYS | BOOL_KEYS | LIST_KEYS | set(CHOICE_KEYS))}",
            {"field": key},
        )

    def _save(self, name: Optional[str]) -> str:
        if self.result is None:
            self.run(save=False)
        if self.result is None:
            return "当前没有可保存的成功结果。"
        if name:
            filename = name if name.endswith(".json") else f"{name}.json"
            path = os.path.join(self.runs_dir, filename)
            atomic_write_json(path, self.result.record)
        else:
            path = save_run_record(self.result.record, self.runs_dir)
        self.last_saved_path = path
        return f"已保存当前运行记录: {path}"

    def _history(self) -> str:
        records = list_run_records(self.runs_dir)
        if not records:
            return f"运行目录 {self.runs_dir} 中暂无记录。"
        lines = [f"运行记录目录: {self.runs_dir}"]
        for rec in records:
            lines.append(
                f"  {rec['run_id']}  {rec['timestamp']}  status={rec['status']} "
                f"W={rec['window_size']} S={rec['stride']} "
                f"pool={','.join(rec['pool_types'] or [])} "
                f"overlap={rec['overlap_vertices']} diff={rec['diff_entries']} "
                f"conflict={rec['max_response_conflicts']}"
            )
        return "\n".join(lines)

    def _compare(self, args: List[str]) -> str:
        if len(args) != 2:
            return "用法: compare <记录A> <记录B>（可用 run_id 前缀或文件路径）"
        path_a = resolve_run_ref(self.runs_dir, args[0])
        path_b = resolve_run_ref(self.runs_dir, args[1])
        if not path_a or not path_b:
            return f"找不到记录: {args[0]!r} / {args[1]!r}；可用 history 查看。"
        comparison = compare_records(path_a, path_b)
        lines = [
            f"对比 A: {comparison['a']['run_id']} ({path_a})",
            f"      结果: {json.dumps(comparison['a']['outcome'], ensure_ascii=False)}",
            f"对比 B: {comparison['b']['run_id']} ({path_b})",
            f"      结果: {json.dumps(comparison['b']['outcome'], ensure_ascii=False)}",
        ]
        if comparison["config_diff"]:
            lines.append("配置差异:")
            for key, diff in comparison["config_diff"].items():
                lines.append(f"  {key}: A={json.dumps(diff['a'], ensure_ascii=False)} "
                             f"-> B={json.dumps(diff['b'], ensure_ascii=False)}")
        else:
            lines.append("配置摘要无差异。")
        return "\n".join(lines)


def _default_config():
    from .config import PoolConfig

    return PoolConfig()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="牙模网格窗口池化与边界归属本机工作台（交互演示）"
    )
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST,
                        help="输入清单 JSON 路径（默认 data/inputs_manifest.json）")
    parser.add_argument("--runs-dir", default=None, help="运行记录目录（默认 <仓库>/runs）")
    args = parser.parse_args(argv)

    try:
        session = DemoSession(manifest_path=args.manifest, runs_dir=args.runs_dir)
    except WorkbenchError as exc:
        print(render_workbench_error(exc), file=sys.stderr)
        return EXIT_CODES.get(exc.code, 1)

    print(render_mesh_info(session.mesh))
    print(HELP_TEXT)
    if session.bootstrap_output:
        print(session.bootstrap_output)

    stream = sys.stdin
    if stream.isatty():
        while not session.should_quit:
            try:
                line = input("dentalpool> ")
            except (EOFError, KeyboardInterrupt):
                print()
                break
            output = session.handle_command(line)
            if output:
                print(output)
    else:
        for line in stream:
            output = session.handle_command(line)
            if output:
                print(output)
            if session.should_quit:
                break
    return 0


if __name__ == "__main__":
    sys.exit(main())
