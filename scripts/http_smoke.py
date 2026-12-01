"""HTTP 接口冒烟测试：健康检查、查询、局部重算、提交巡检与统一错误码。"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
BATCH = sys.argv[2] if len(sys.argv) > 2 else "current"
ROOT = sys.argv[3] if len(sys.argv) > 3 else "."

failures: list[str] = []


def call(method: str, path: str, body: dict | None = None, timeout: int = 300):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" —— {detail}" if detail else ""))
    if not ok:
        failures.append(name)


status, body = call("GET", "/health")
check("GET /health", status == 200 and body.get("ok") is True, str(body)[:120])

status, body = call("GET", "/api/batches")
batch_ids = [b["batch_id"] for b in body.get("batches", [])]
check("GET /api/batches 含 baseline/current", status == 200 and {"baseline", BATCH} <= set(batch_ids), str(batch_ids))

status, body = call("GET", f"/api/regions?batch={BATCH}")
regions = body.get("regions", [])
check("GET /api/regions 返回候选区域", status == 200 and len(regions) >= 1, f"{len(regions)} 个区域")
if regions:
    ranks = [r["priority_rank"] for r in regions]
    check("区域已按优先级排序", ranks == sorted(ranks), str(ranks))

status, body = call("GET", "/api/keypoints/KP-001")
check("GET /api/keypoints/KP-001 历史可查", status == 200 and "history" in body, f"{len(body.get('history', []))} 条")

status, body = call("GET", "/api/parts/P03/history")
check("GET /api/parts/P03/history", status == 200 and "history" in body)

status, body = call("POST", "/api/recompute", {"batch_id": BATCH, "keypoints": ["KP-001", "KP-002", "KP-003"]})
comp = body.get("result", {}).get("comparison", {})
check("POST /api/recompute 关键点子集一致", status == 200 and comp.get("consistent") is True,
      f"mismatches={comp.get('mismatch_count')}")

status, body = call("POST", "/api/recompute", {"batch_id": BATCH, "parts": ["P03"]})
comp = body.get("result", {}).get("comparison", {})
check("POST /api/recompute 部件范围一致", status == 200 and comp.get("consistent") is True,
      f"parts={body.get('result', {}).get('affected_parts')}")

import os

cur_dir = os.path.abspath(os.path.join(ROOT, "datasets", "current"))
status, body = call("POST", "/api/inspections",
                     {"inspection_dir": cur_dir, "batch_id": "http_current", "role": "inspection"})
check("POST /api/inspections 提交巡检目录并处理", status == 200 and body.get("ok") is True,
      json.dumps(body.get("summary", body), ensure_ascii=False)[:200])

status, body = call("POST", "/api/inspections", {"inspection_dir": "/nonexistent/artguard/dir"})
err = body.get("error", {})
check("缺失目录返回 E_MISSING_FILE 与中文说明",
      status == 404 and err.get("code") == "E_MISSING_FILE"
      and ("缺少" in err.get("message", "") or "不存在" in err.get("message", "")),
      f"status={status} code={err.get('code')}")

status, body = call("POST", "/api/recompute", {"batch_id": BATCH, "keypoints": ["KP-999"]})
err = body.get("error", {})
check("未知关键点返回 E_KEYPOINT", status == 422 and err.get("code") == "E_KEYPOINT",
      f"status={status} code={err.get('code')}")

status, body = call("GET", "/api/regions?batch=does_not_exist")
err = body.get("error", {})
check("未知批次返回统一业务码", status >= 400 and err.get("code") in ("E_MISSING_FILE", "E_RECORD_VERSION"),
      f"status={status} code={err.get('code')}")

print("\nHTTP 冒烟结果：", "全部通过 ✅" if not failures else f"失败 {failures}")
sys.exit(1 if failures else 0)
