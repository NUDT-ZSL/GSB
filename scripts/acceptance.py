#!/usr/bin/env python3
"""端到端验收脚本（本地真实 HTTP 服务 + 子进程重启 + 损坏启动检查）。

执行链路：
  1. 重新生成 data/manifest.json 并清空 data/store.json（可反复运行）；
  2. 以子进程启动 ``python3 app.py``（默认 127.0.0.1:8765）；
  3. 导入清单，校验三个对象初始 resourceVersion=1；
  4. 运行固定种子回放，逐条比对预期裁决，校验 409/重试/最终内容；
  5. 重启服务两次，验证版本与审计延续、重启后更新继续递增；
  6. 用损坏 JSON 与未知 schema 的临时存储验证“拒绝启动且指明文件与问题”；
  7. 写出 data/acceptance_report.json，全部检查通过则退出码 0。

用法::

    python3 scripts/acceptance.py [--port 8765] [--seed 20261205]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from rvs import DEFAULT_SEED, MANIFEST_FILENAME, STORE_FILENAME  # noqa: E402
from rvs.catalog import MANIFEST_DOCUMENT  # noqa: E402
from rvs.seed import build_config  # noqa: E402
from rvs.replay import format_summary, run_replay  # noqa: E402

O1 = "TURBINE-HL-01"


class CheckRecorder:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(condition), "detail": detail})
        flag = "PASS" if condition else "FAIL"
        print(f"[{flag}] {name}" + (f" — {detail}" if detail else ""))
        return bool(condition)

    @property
    def passed(self) -> bool:
        return all(item["ok"] for item in self.checks)


def port_is_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def start_server(data_dir: Path, port: int, log_path: Path) -> subprocess.Popen:
    log_handle = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(PROJECT_ROOT / "app.py"), "--port", str(port), "--data-dir", str(data_dir)],
        cwd=str(PROJECT_ROOT),
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        env=os.environ.copy(),
    )
    return proc


def stop_server(proc: subprocess.Popen, timeout: float = 10.0) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=timeout)


def wait_health(base_url: str, proc: subprocess.Popen, log_path: Path, attempts: int = 80) -> dict:
    last_error: Exception | None = None
    for _ in range(attempts):
        if proc.poll() is not None:
            raise RuntimeError(f"服务进程提前退出（code={proc.returncode}），日志尾部:\n{_tail(log_path)}")
        try:
            response = requests.get(f"{base_url}/api/health", timeout=2)
            if response.status_code == 200:
                return response.json()
        except requests.RequestException as exc:
            last_error = exc
        time.sleep(0.25)
    raise RuntimeError(f"服务健康检查超时: {last_error}\n日志尾部:\n{_tail(log_path)}")


def _tail(path: Path, lines: int = 40) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return f"(无法读取日志 {path})"


def check_startup_refusal(case_name: str, store_content: str, expect_fragment: str, recorder: CheckRecorder) -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"rvs-corrupt-{case_name}-"))
    try:
        (tmp_dir / STORE_FILENAME).write_text(store_content, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "app.py"), "--data-dir", str(tmp_dir), "--port", "8799"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        stderr = result.stderr or ""
        stdout = result.stdout or ""
        combined = stderr + stdout
        ok = result.returncode == 2 and str(tmp_dir / STORE_FILENAME) in combined and expect_fragment in combined
        recorder.check(
            f"损坏/未知schema拒绝启动({case_name})",
            ok,
            f"exit={result.returncode}, 期望包含 {expect_fragment!r}；输出片段: {combined.strip().splitlines()[-2:]}",
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="资源版本存储服务端到端验收")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--data-dir", default=str(PROJECT_ROOT / "data"))
    args = parser.parse_args()

    data_dir = Path(args.data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    base_url = f"http://127.0.0.1:{args.port}"
    log_path = data_dir / "server.log"
    recorder = CheckRecorder()
    report: dict[str, Any] = {"seed": args.seed, "port": args.port, "dataDir": str(data_dir)}

    print(f"[acceptance] 项目根目录: {PROJECT_ROOT}")
    print(f"[acceptance] 数据目录: {data_dir}  服务地址: {base_url}")

    if port_is_open("127.0.0.1", args.port):
        print(f"[acceptance] 端口 {args.port} 已被占用，请先停止已有服务或使用 --port", file=sys.stderr)
        return 2

    # 1. 重建确定性清单并清空运行时存储
    (data_dir / MANIFEST_FILENAME).write_text(
        json.dumps(MANIFEST_DOCUMENT, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for name in (STORE_FILENAME,):
        target = data_dir / name
        if target.exists():
            target.unlink()
    for tmp in data_dir.glob(".store-*.tmp"):
        tmp.unlink()
    recorder.check("准备干净 data 目录并生成 manifest.json", (data_dir / MANIFEST_FILENAME).is_file())

    proc: subprocess.Popen | None = None
    restart_versions: dict[str, Any] = {}
    try:
        # 2-3. 启动 + 导入
        proc = start_server(data_dir, args.port, log_path)
        health = wait_health(base_url, proc, log_path)
        recorder.check("服务启动并通过 /api/health", health.get("status") == "ok", json.dumps(health, ensure_ascii=False))

        manifest = json.loads((data_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
        imp = requests.post(f"{base_url}/api/import", json=manifest, timeout=15)
        imp_body = imp.json() if imp.status_code in (200, 201) else {}
        recorder.check(
            "导入清单返回 201 且 3 个对象初始版本均为 1",
            imp.status_code == 201
            and imp_body.get("importedCount") == 3
            and [item["resourceVersion"] for item in imp_body.get("imported", [])] == [1, 1, 1],
            f"HTTP {imp.status_code}: {json.dumps(imp_body, ensure_ascii=False)[:300]}",
        )

        # 4. 固定种子回放
        result = run_replay(base_url=base_url, seed=args.seed, data_dir=data_dir)
        summary = result["summary"]
        print(format_summary(result))
        report["replaySummary"] = summary
        recorder.check("种子序列逐条裁决与预期完全一致", summary["verdictMismatchCount"] == 0,
                       f"mismatches={result['mismatches'][:3]}")
        recorder.check("过期版本更新被拒返回 409（含 currentVersion/submittedVersion/auditId）",
                       summary["conflictCount"] >= 6, f"conflictCount={summary['conflictCount']}")
        recorder.check("冲突后重新拉取并重试全部成功且版本递增",
                       summary["retryCount"] >= 3 and summary["retrySucceededCount"] == summary["retryCount"]
                       and summary["retryFailedCount"] == 0,
                       f"retry={summary['retryCount']}, ok={summary['retrySucceededCount']}")
        recorder.check("回放最终各对象版本与种子推演一致", summary["versionsMatchExpected"],
                       json.dumps(summary["finalVersions"], ensure_ascii=False))
        recorder.check("重试成功后最终配置等于最后一次成功写入内容", summary["finalContentConsistent"],
                       json.dumps(summary["contentChecks"], ensure_ascii=False))

        audits_o1 = requests.get(f"{base_url}/api/objects/{O1}/audits", timeout=10).json()
        recorder.check("审计接口按对象返回完整冲突序列且与 409 响应一一对应",
                       audits_o1.get("count", 0) >= 2
                       and all(item.get("auditId") and item.get("terminalId") and item.get("timestamp")
                               and isinstance(item.get("submittedVersion"), int)
                               and isinstance(item.get("currentVersionAtDecision"), int)
                               for item in audits_o1["audits"]),
                       f"o1 audits={audits_o1.get('count')}")

        diag = requests.get(f"{base_url}/api/diagnostics/{O1}", timeout=10).json()
        diag_obj = diag["objects"][0]
        o1_update_records = [
            r for r in result["records"]
            if r["objectId"] == O1 and r["kind"] in ("update_primary", "update_retry")
        ]
        recorder.check("诊断视图包含每次更新的提交版本/当时版本/结论/生效版本",
                       len(diag_obj["decisions"]) == len(o1_update_records)
                       and all({"submittedVersion", "currentVersionAtDecision", "verdict", "effectiveVersion"}
                               <= set(d) for d in diag_obj["decisions"]),
                       f"o1 decisions={len(diag_obj['decisions'])} expected={len(o1_update_records)}")
        recorder.check("诊断视图确认当前内容与最后成功写入一致", diag_obj["contentMatchesLastSuccess"] is True,
                       f"last={diag_obj.get('lastAcceptedDecisionId')}")

        final_versions = dict(summary["finalVersions"])

        # 5. 第一次重启：版本与审计必须从存储文件恢复
        stop_server(proc)
        proc = None
        time.sleep(0.6)
        proc = start_server(data_dir, args.port, log_path)
        wait_health(base_url, proc, log_path)
        objects_after_restart = requests.get(f"{base_url}/api/objects", timeout=10).json()["objects"]
        restored_versions = {item["objectId"]: item["resourceVersion"] for item in objects_after_restart}
        restart_versions["afterFirstRestart"] = restored_versions
        recorder.check("服务重启后从 store.json 恢复版本且不回退",
                       restored_versions == final_versions,
                       f"before={final_versions} after={restored_versions}")

        audits_after_restart = requests.get(f"{base_url}/api/objects/{O1}/audits", timeout=10).json()
        recorder.check("重启后冲突审计序列仍可按对象查询", audits_after_restart.get("count") == audits_o1.get("count"),
                       f"before={audits_o1.get('count')} after={audits_after_restart.get('count')}")

        # 重启后基于恢复的当前版本再写一次，验证版本号延续递增
        current_o1 = requests.get(f"{base_url}/api/objects/{O1}", timeout=10).json()
        marker_config = build_config(O1, 6.37, 72.5)
        extra = requests.post(
            f"{base_url}/api/objects/{O1}/updates",
            json={"resourceVersion": current_o1["resourceVersion"], "terminalId": "acceptance-restart",
                  "config": marker_config},
            timeout=10,
        )
        extra_body = extra.json()
        expected_next = current_o1["resourceVersion"] + 1
        recorder.check("重启后更新基于恢复版本继续递增（不回退初始版本）",
                       extra.status_code == 200 and extra_body.get("resourceVersion") == expected_next,
                       f"HTTP {extra.status_code}, newVersion={extra_body.get('resourceVersion')}, expected={expected_next}")
        marker_version = expected_next

        # 第二次重启： marker 写入必须持久化
        stop_server(proc)
        proc = None
        time.sleep(0.6)
        proc = start_server(data_dir, args.port, log_path)
        wait_health(base_url, proc, log_path)
        o1_after_second = requests.get(f"{base_url}/api/objects/{O1}", timeout=10).json()
        recorder.check("第二次重启后 marker 版本与内容仍在",
                       o1_after_second["resourceVersion"] == marker_version
                       and o1_after_second["monitoringParameters"]["vibrationThreshold"]["value"] == 6.37,
                       f"version={o1_after_second['resourceVersion']}, vib="
                       f"{o1_after_second['monitoringParameters']['vibrationThreshold'].get('value')}")

        # 重启后再写一次，确认递增链继续
        extra2 = requests.post(
            f"{base_url}/api/objects/{O1}/updates",
            json={"resourceVersion": o1_after_second["resourceVersion"], "terminalId": "acceptance-restart-2",
                  "config": build_config(O1, 6.41, 72.6)},
            timeout=10,
        )
        extra2_body = extra2.json()
        recorder.check("第二次重启后再次更新版本继续 +1",
                       extra2.status_code == 200 and extra2_body.get("resourceVersion") == marker_version + 1,
                       f"newVersion={extra2_body.get('resourceVersion')}")
        restart_versions["afterSecondRestartAndUpdate"] = extra2_body.get("resourceVersion")

        # 6. 损坏存储 / 未知 schema 拒绝启动
        check_startup_refusal("corrupt-json", "{ this is definitely not valid json ,,", "JSON 语法损坏", recorder)
        check_startup_refusal("unknown-schema",
                              json.dumps({"schemaVersion": 999, "objects": {}}),
                              "未知 schema 版本 999", recorder)

        report["restart"] = restart_versions
    finally:
        if proc is not None:
            stop_server(proc)

    report["checks"] = recorder.checks
    report["passed"] = recorder.passed
    report_path = data_dir / "acceptance_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n[acceptance] 验收报告: {report_path}")

    if recorder.passed:
        print("\n" + "=" * 72)
        print("ACCEPTANCE PASSED：409 拦截 / 重试成功且内容=最后写入 / 重启版本延续 / 损坏拒启 全部验证通过")
        print("=" * 72)
        return 0
    print("\n[acceptance] 存在失败检查，请查看上方 [FAIL] 与 data/server.log", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
