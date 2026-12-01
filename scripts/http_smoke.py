#!/usr/bin/env python3
"""对已启动的 claim_pipeline.server 做冒烟与幂等校验。

用法：python3 scripts/http_smoke.py [base_url]  （默认 http://127.0.0.1:8765）
也可被 scripts/live_check.py 以 run_checks(base) 方式复用。
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


# 本地回环服务直连，绕过环境中可能存在的 HTTP 代理
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(base: str, payload: dict) -> tuple[int, dict, dict]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/api/v1/analyze", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with OPENER.open(req, timeout=20) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        headers = dict(exc.headers)
        exc.close()
        return exc.code, json.loads(raw.decode("utf-8")), headers


def call_raw(base: str, payload: dict) -> tuple[int, bytes, dict]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/api/v1/analyze", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with OPENER.open(req, timeout=20) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        headers = dict(exc.headers)
        exc.close()
        return exc.code, raw, headers


def run_checks(base: str) -> int:
    with OPENER.open(f"{base}/healthz", timeout=5) as resp:
        health = json.loads(resp.read().decode("utf-8"))
    assert health["ok"] is True, health
    print("[smoke] /healthz OK:", health["service"])

    payload = {
        "manifest_path": "data/samples_claims.json",
        "config_path": "data/sampling_config.json",
    }
    status1, bytes1, _headers1 = call_raw(base, payload)
    status2, bytes2, headers2 = call_raw(base, payload)
    first = json.loads(bytes1.decode("utf-8"))
    assert status1 == 200 and first["ok"], (status1, first)
    assert first["summary"]["retained_samples"] == 10, first["summary"]
    assert headers2.get("X-Idempotent-Replay") == "true", headers2
    assert bytes1 == bytes2, "同一请求两次响应字节不一致"
    print(f"[smoke] analyze OK: groups={first['summary']['duplicate_group_count']} "
          f"retained={first['summary']['retained_samples']} "
          f"plan_sha={first['sampling_plan']['plan_sha256'][:16]}")
    print("[smoke] 重复提交字节一致且幂等回放:", headers2.get("X-Idempotent-Replay"))

    for config_name, code in [
        ("data/config_bad_threshold.json", "E_THRESH"),
        ("data/config_missing_seed.json", "E_SEED"),
    ]:
        status, err, _ = call(
            base,
            {"manifest_path": "data/samples_claims.json", "config_path": config_name},
        )
        assert status == 400 and err.get("error_code") == code, (status, err)
        print(f"[smoke] 错误码 {code} 正确返回 HTTP 400")

    bad_status, bad_result, _ = call(
        base,
        {
            "manifest_path": "data/samples_with_bad_rows.json",
            "config_path": "data/sampling_config.json",
        },
    )
    assert bad_status == 200 and bad_result["ok"], bad_result
    assert len(bad_result["skipped_samples"]) == 4, bad_result["skipped_samples"]
    print("[smoke] 坏样本清单跳过 4 条且服务不中断")
    print("[smoke] ALL CHECKS PASSED")
    return 0


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
    return run_checks(base)


if __name__ == "__main__":
    raise SystemExit(main())
