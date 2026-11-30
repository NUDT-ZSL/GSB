"""验收检查: 已知偏差核对 / 不变量 / 诊断分类 / 用印关联 / 关键路径归因 /
增量与全量一致性 / 缺失 span 注入 / HTTP 接口 / 非法输入退出码.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import urllib.error

from . import engine
from .generator import TRUE_OFFSETS, generate_batches
from .models import build_call_index
from .store import Store

SKEW_TOLERANCE_MS = 40.0


class _Check:
    def __init__(self):
        self.results = []

    def add(self, name, ok, detail=""):
        self.results.append({"name": name, "passed": bool(ok), "detail": detail})

    def expect(self, name, cond, detail=""):
        self.add(name, bool(cond), detail)
        return cond


def _walk_nodes(node):
    yield node
    for child in node["children"]:
        yield from _walk_nodes(child)


def _tree_nodes(tree):
    for root in tree["roots"]:
        yield from _walk_nodes(root)


def _ingest(store, batch):
    text = json.dumps(batch, ensure_ascii=False, sort_keys=True)
    import hashlib

    from .models import parse_batch

    spans, events, retract, batch_id = parse_batch(text)
    version = store.ingest_batch(
        batch_id, spans, events, retract, hashlib.sha256(text.encode("utf-8")).hexdigest()
    )
    return engine.rebuild(store, version=version)


def _clean_idx(idx):
    return idx % 11 != 5 and idx % 13 != 7 and idx % 17 != 9 and idx % 19 != 4 and idx != 8


def run_verification(workdir):
    chk = _Check()
    if os.path.isdir(workdir):
        shutil.rmtree(workdir)
    os.makedirs(workdir, exist_ok=True)
    batch1, batch2, batch3, truth = generate_batches()

    # ---------- 阶段1: 首批摄入 + 偏差估计 ----------
    db1 = os.path.join(workdir, "main.db")
    store = Store(db1)
    out1 = _ingest(store, batch1)
    skew = out1["skew"]

    chk.expect("baseline_is_gateway", skew["baseline_service"] == "gateway")
    offsets = {e["service"]: e["offset_ms"] for e in skew["service_offsets"]}
    marks = {e["service"]: e for e in skew["service_offsets"]}
    for svc, true_off in sorted(TRUE_OFFSETS.items()):
        est = offsets.get(svc)
        chk.expect(
            "offset_estimate_%s" % svc,
            est is not None and abs(est - true_off) <= SKEW_TOLERANCE_MS,
            "est=%s true=%s" % (est, true_off),
        )
    for edge in skew["edges"]:
        if not edge["reliable"]:
            continue
        true_diff = TRUE_OFFSETS.get(edge["child_service"], 0) - TRUE_OFFSETS.get(
            edge["parent_service"], 0
        )
        if edge["parent_service"] in TRUE_OFFSETS and edge["child_service"] in TRUE_OFFSETS:
            chk.expect(
                "interval_contains_truth_%s_%s" % (edge["parent_service"], edge["child_service"]),
                edge["low_ms"] - 1e-6 <= true_diff <= edge["high_ms"] + 1e-6,
                "interval=[%.1f, %.1f] true=%.1f"
                % (edge["low_ms"], edge["high_ms"], true_diff),
            )
    edge_map = {(e["parent_service"], e["child_service"]): e for e in skew["edges"]}
    audit_edge = edge_map.get(("contract", "audit"))
    chk.expect(
        "bound_too_narrow_marked",
        audit_edge is not None and not audit_edge["reliable"]
        and audit_edge["reason"] == "BOUND_TOO_NARROW",
        json.dumps(audit_edge, ensure_ascii=False) if audit_edge else "edge missing",
    )
    chk.expect(
        "no_path_service_marked",
        marks.get("standalone", {}).get("reason") == "NO_PATH_TO_BASELINE"
        and not marks.get("standalone", {}).get("reliable", True),
    )
    chk.expect("call_index_built", "seal" in build_call_index(store.all_spans()))

    # ---------- 阶段2: 校正不变量 / 拓扑 / 诊断分类 ----------
    results1 = out1["results"]
    invariant_ok = True
    for trace_id, res in results1.items():
        for node in _tree_nodes(res["tree"]):
            if node["end_ms"] < node["start_ms"] - 1e-6:
                invariant_ok = False
            for child in node["children"]:
                if (
                    child["start_ms"] < node["start_ms"] - 1e-6
                    or child["end_ms"] > node["end_ms"] + 1e-6
                ):
                    invariant_ok = False
    chk.expect("causal_invariants_hold", invariant_ok)

    def cats(res):
        return {d["category"] for d in res["diagnostics"]}

    chk.expect(
        "missing_parent_detected",
        all(
            "MISSING_PARENT" in cats(results1["t-%04d" % i])
            for i in (5, 16, 27)
        ),
    )
    chk.expect(
        "orphan_span_detected",
        all("ORPHAN_SPAN" in cats(results1["t-%04d" % i]) for i in (7, 20)),
    )
    chk.expect(
        "inverted_interval_repaired",
        any(
            r["rule"] == "INVERTED_INTERVAL" for r in results1["t-0009"]["repairs"]
        ),
    )
    edges_t0 = results1["t-0000"]["edges"]
    chk.expect(
        "cross_service_edges",
        any(e["cross_service"] for e in edges_t0)
        and all("duration_ms" in e and "status" in e for e in edges_t0),
    )

    # ---------- 阶段3: 用印关联 ----------
    assoc_ok = True
    for i in range(30):
        if not _clean_idx(i):
            continue
        rec = results1["t-%04d" % i]["seal_associations"][0]
        if rec["span_id"] != "t-%04d-seal" % i or rec["confidence"] < 0.9:
            assoc_ok = False
    chk.expect("seal_events_bound", assoc_ok)
    chk.expect(
        "seal_event_ambiguous",
        results1["t-0004"]["seal_associations"][0]["ambiguous"] is True
        and len(results1["t-0004"]["seal_associations"][0]["candidates"]) >= 2,
    )

    # ---------- 阶段4: 关键路径与归因 ----------
    dominant_ok = True
    for i in range(30):
        if not _clean_idx(i):
            continue
        res = results1["t-%04d" % i]
        expect = "合同服务"
        if i % 5 == 1:
            expect = "身份核验"
        elif i % 5 == 3:
            expect = "印章盖章"
        if res["dominant_stage"] != expect:
            dominant_ok = False
        if not res["critical_path"]["path"]:
            dominant_ok = False
        if not any(a["stage"] == "存证" for a in res["attribution"]):
            dominant_ok = False
    chk.expect("critical_path_and_attribution", dominant_ok)

    # ---------- 阶段5: 追加批次 -> 增量重建 ----------
    out2 = _ingest(store, batch2)
    new_ids = {"t-%04d" % i for i in range(30, 45)}
    chk.expect(
        "incremental_only_new_traces",
        set(out2["rebuilt_trace_ids"]) == new_ids,
        "rebuilt=%d skipped=%d" % (len(out2["rebuilt_trace_ids"]), len(out2["skipped_trace_ids"])),
    )

    # ---------- 阶段6: 注入缺失 span -> 仅受影响链重建 ----------
    out3 = _ingest(store, batch3)
    chk.expect(
        "retract_triggers_single_trace",
        out3["rebuilt_trace_ids"] == ["t-0003"],
        "rebuilt=%s" % out3["rebuilt_trace_ids"],
    )
    chk.expect(
        "retracted_trace_missing_parent",
        "MISSING_PARENT" in cats(out3["results"]["t-0003"]),
    )

    # ---------- 阶段7: 增量结果与全量重建一致 (version 元数据除外) ----------
    def _strip_version(res):
        return {k: v for k, v in res.items() if k != "version"}

    incremental = {t: _strip_version(store.get_trace_result(t)) for t in store.trace_ids()}
    engine.rebuild(store, full=True)
    full = {t: _strip_version(store.get_trace_result(t)) for t in store.trace_ids()}
    chk.expect(
        "incremental_equals_full",
        incremental == full,
        "traces=%d" % len(full),
    )

    # ---------- 阶段8: 中断后按版本恢复 ----------
    t3_before_close = store.get_trace_result("t-0003")
    store.close()
    store2 = Store(db1)
    chk.expect(
        "resume_from_snapshot",
        store2.current_version() == 3
        and store2.get_trace_result("t-0003") == t3_before_close,
    )
    store2.close()

    # ---------- 阶段9: HTTP 接口 ----------
    from .server import serve

    http_db = os.path.join(workdir, "http.db")
    http_store = Store(http_db)
    httpd = serve(http_store, port=0)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:%d/v1/batches" % port,
            data=json.dumps(batch1).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        chk.expect(
            "http_post_batch",
            body["version"] == 1 and "skew" in body and len(body["traces"]) > 0,
        )
        with urllib.request.urlopen(
            "http://127.0.0.1:%d/v1/traces/t-0000" % port, timeout=10
        ) as resp:
            trace_body = json.loads(resp.read().decode("utf-8"))
        chk.expect(
            "http_get_trace",
            trace_body["trace_id"] == "t-0000" and "critical_path" in trace_body,
        )
        try:
            bad_req = urllib.request.Request(
                "http://127.0.0.1:%d/v1/batches" % port,
                data=json.dumps({"spans": [{"span_id": "x"}]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(bad_req, timeout=10)
            chk.expect("http_invalid_span_rejected", False, "no 400 raised")
        except urllib.error.HTTPError as exc:
            err = json.loads(exc.read().decode("utf-8"))
            chk.expect(
                "http_invalid_span_rejected",
                exc.code == 400 and err["error"]["code"] == "E_INVALID_SPAN",
            )
    finally:
        httpd.shutdown()
        httpd.server_close()
        http_store.close()

    # ---------- 阶段10: CLI 非法输入退出码 ----------
    bad_path = os.path.join(workdir, "bad_batch.json")
    with open(bad_path, "w", encoding="utf-8") as fh:
        json.dump({"spans": [{"span_id": "x"}]}, fh)
    proc = subprocess.run(
        [sys.executable, "-m", "sigdiag", "rebuild", "--db",
         os.path.join(workdir, "bad.db"), "--batch", bad_path],
        capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    chk.expect(
        "cli_exit_code_and_business_code",
        proc.returncode == 2 and "E_INVALID_SPAN" in proc.stderr,
        "rc=%d stderr=%s" % (proc.returncode, proc.stderr.strip()[:200]),
    )

    passed = all(r["passed"] for r in chk.results)
    return {
        "passed": passed,
        "checks": chk.results,
        "failed": [r["name"] for r in chk.results if not r["passed"]],
    }


if __name__ == "__main__":
    report = run_verification(tempfile.mkdtemp(prefix="sigdiag-verify-"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["passed"] else 1)
