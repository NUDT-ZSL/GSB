"""固定种子样本生成器: 产出带已知时钟偏差的 span 集与用印事件.

服务拓扑: gateway(基准) -> contract -> {identity, seal -> evidence}
观测时间 = 真实时间 + 服务时钟偏移 + 小抖动, 真值见 TRUE_OFFSETS.
确定性注入异常: 缺失父 span / 孤儿 span / 区间倒置 / 用印歧义 /
边界过窄服务对 / 无估计路径服务, 用于覆盖验收场景.
"""

import json
import random

SEED = 20261201
T0 = 1_700_000_000_000.0

# 各服务本地时钟相对基准(gateway)的真实偏移 ms: observed = true + offset
TRUE_OFFSETS = {
    "gateway": 0.0,
    "contract": 40.0,
    "identity": 150.0,
    "seal": -90.0,
    "evidence": 260.0,
}

BASE_DURATION = 2000  # 相邻 trace 基准时间间隔


def _span(trace_id, span_id, parent_id, service, operation, start, end, status="OK"):
    return {
        "trace_id": trace_id,
        "span_id": span_id,
        "parent_id": parent_id,
        "service": service,
        "operation": operation,
        "call_id": "%s:%s" % (trace_id, span_id),
        "start_ms": round(start, 3),
        "end_ms": round(end, 3),
        "status": status,
    }


def _observe(true_start, true_end, service, rng):
    offset = TRUE_OFFSETS[service]
    return (
        true_start + offset + rng.uniform(-3, 3),
        true_end + offset + rng.uniform(-3, 3),
    )


def _gen_trace(idx, rng):
    """生成单条 trace 的 (spans, events)."""
    trace_id = "t-%04d" % idx
    base = T0 + idx * BASE_DURATION
    spans, events = [], []

    gw_s, gw_e = base, base + 1000
    ct_s, ct_e = base + 100, base + 900
    # 子 span 在父区间内随机分布且可贴近两侧边界, 使交集中点逼近真实偏移
    id_dur = 520 if idx % 5 == 1 else 250
    id_s = base + rng.uniform(110, 890 - id_dur - 10)
    id_e = id_s + id_dur
    seal_dur = 500 if idx % 5 == 3 else 260
    seal_s = base + rng.uniform(110, 890 - seal_dur - 10)
    seal_e = seal_s + seal_dur
    ev_s = seal_s + rng.uniform(10, seal_dur - 120)
    ev_e = ev_s + 100

    status_id = "ERROR" if idx % 6 == 2 else "OK"

    o = _observe(gw_s, gw_e, "gateway", rng)
    spans.append(_span(trace_id, "%s-gw" % trace_id, None, "gateway", "POST /sign", *o))
    ct_obs = _observe(ct_s, ct_e, "contract", rng)
    spans.append(_span(trace_id, "%s-ct" % trace_id, "%s-gw" % trace_id, "contract",
                       "contract.create", *ct_obs))
    o = _observe(id_s, id_e, "identity", rng)
    spans.append(_span(trace_id, "%s-id" % trace_id, "%s-ct" % trace_id, "identity",
                       "identity.verify", *o, status=status_id))
    o = _observe(seal_s, seal_e, "seal", rng)
    spans.append(_span(trace_id, "%s-seal" % trace_id, "%s-ct" % trace_id, "seal",
                       "seal.apply", *o))
    o = _observe(ev_s, ev_e, "evidence", rng)
    ev_span = _span(trace_id, "%s-ev" % trace_id, "%s-seal" % trace_id, "evidence",
                    "evidence.store", *o)
    spans.append(ev_span)

    # 用印事件: 印章服务本地时钟打点, 落在 seal span 真实区间内
    evt_true = seal_s + (seal_e - seal_s) / 2
    events.append({
        "event_id": "e-%04d" % idx,
        "trace_id": trace_id,
        "request_id": "%s:%s-seal" % (trace_id, trace_id),
        "ts_ms": round(evt_true + TRUE_OFFSETS["seal"] + rng.uniform(-3, 3), 3),
        "action": "seal.apply",
    })

    # ---- 确定性异常注入 ----
    if idx % 11 == 5:  # 缺失父 span: 丢掉 contract, 子 span 成为缺失父节点
        spans = [s for s in spans if s["span_id"] != "%s-ct" % trace_id]
    if idx % 13 == 7:  # 孤儿 span: 无父引用的游离节点
        o = _observe(base + 950, base + 990, "contract", rng)
        spans.append(_span(trace_id, "%s-orphan" % trace_id, None, "contract",
                           "contract.asyncCallback", *o))
    if idx % 17 == 9:  # 区间倒置
        ev_span["end_ms"] = ev_span["start_ms"] - 15
    if idx % 19 == 4:  # 用印歧义: 重试 seal span 与事件同请求标识且时间重叠
        o = _observe(seal_s + 10, seal_e - 10, "seal", rng)
        retry = _span(trace_id, "%s-seal2" % trace_id, "%s-ct" % trace_id, "seal",
                      "seal.retry", *o)
        retry["call_id"] = "%s:%s-seal" % (trace_id, trace_id)
        spans.append(retry)
    if idx == 8:  # 边界过窄: audit span 与父区间完全重合, 可行域宽度为 0
        spans.append(_span(trace_id, "%s-audit" % trace_id, "%s-ct" % trace_id, "audit",
                           "audit.fill", ct_obs[0], ct_obs[1]))
    return spans, events


def generate_batches():
    """返回 (batch_001, batch_002, batch_003, ground_truth)."""
    rng = random.Random(SEED)
    spans1, events1 = [], []
    for idx in range(30):
        s, e = _gen_trace(idx, rng)
        spans1.extend(s)
        events1.extend(e)
    # 无估计路径服务: 独立根, 与基准服务无任何父子对
    spans1.append(_span("t-standalone-0", "t-standalone-0-root", None, "standalone",
                        "standalone.ping", T0 + 5, T0 + 105))

    spans2, events2 = [], []
    for idx in range(30, 45):
        s, e = _gen_trace(idx, rng)
        spans2.extend(s)
        events2.extend(e)

    batch_001 = {"batch_id": "batch-001", "spans": spans1, "seal_events": events1}
    batch_002 = {"batch_id": "batch-002", "spans": spans2, "seal_events": events2}
    # 注入缺失 span: 撤回 t-0003 的 contract span, 触发该链增量重建
    batch_003 = {
        "batch_id": "batch-003",
        "spans": [],
        "seal_events": [],
        "retract_span_ids": ["t-0003-ct"],
    }
    ground_truth = {
        "seed": SEED,
        "baseline_service": "gateway",
        "true_offsets": TRUE_OFFSETS,
        "trace_count_batch_001": 31,
        "trace_count_batch_002": 15,
        "retracted_span_ids": ["t-0003-ct"],
        "expected_dominant_stage": {
            "mod5_eq_1": "身份核验",
            "mod5_eq_3": "印章盖章",
            "otherwise": "合同服务",
        },
    }
    return batch_001, batch_002, batch_003, ground_truth


def write_samples(out_dir):
    import os

    os.makedirs(out_dir, exist_ok=True)
    batches = generate_batches()
    names = ("batch_001.json", "batch_002.json", "batch_003.json", "ground_truth.json")
    paths = []
    for name, payload in zip(names, batches):
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        paths.append(path)
    return paths
