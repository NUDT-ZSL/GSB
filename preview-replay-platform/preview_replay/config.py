"""本地 JSON 配置加载与启动校验。

校验原则：一次性收集全部可定位错误（带 JSON 路径），只要存在任一错误就抛出
ConfigValidationError，调用方必须拒绝启动，绝不以部分配置继续回放。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .errors import ConfigIssue, ConfigValidationError

TEMPLATE_VAR_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
ALLOWED_TEMPLATE_VARS = {
    "instance", "tenant_id", "request_id", "channel", "cache_key",
    "baseline_instance",
}
COMPARABLE_FIELDS = {
    "status", "latency_ms", "preview_fingerprint", "write_kind",
    "error_code", "degraded",
}


def is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def read_json(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise ConfigValidationError([
            ConfigIssue(str(path), "配置文件不存在")])
    except json.JSONDecodeError as exc:
        raise ConfigValidationError([
            ConfigIssue(str(path), f"JSON 解析失败：{exc.msg}（行 {exc.lineno} 列 {exc.colno}）")])
    if not isinstance(data, dict):
        raise ConfigValidationError([
            ConfigIssue(str(path), "配置顶层必须是 JSON 对象")])
    return data


def _require_dict(issues: list, path: str, obj, field: str) -> dict | None:
    value = obj.get(field)
    if not isinstance(value, dict):
        issues.append(ConfigIssue(f"{path}.{field}", "必须是 JSON 对象"))
        return None
    return value


def _check_template(issues: list, path: str, template: str):
    if not isinstance(template, str) or not template:
        issues.append(ConfigIssue(path, "写入目标模板必须是非空字符串"))
        return
    for var in TEMPLATE_VAR_RE.findall(template):
        if var not in ALLOWED_TEMPLATE_VARS:
            issues.append(ConfigIssue(
                path, f"模板变量 {{{var}}} 不在允许集合 {sorted(ALLOWED_TEMPLATE_VARS)} 内"))


def validate_config(config: dict, config_path: Path) -> list[ConfigIssue]:
    """对主配置做完整校验，返回问题列表（空列表表示通过）。"""
    issues: list[ConfigIssue] = []
    path = str(config_path)

    seed = config.get("seed")
    if not is_int(seed):
        issues.append(ConfigIssue(f"{path}#seed", "必须是整数固定种子"))

    clock = _require_dict(issues, path, config, "logical_clock")
    duration_ms = None
    if clock is not None:
        duration_ms = clock.get("duration_ms")
        if not is_int(duration_ms) or duration_ms <= 0:
            issues.append(ConfigIssue(
                f"{path}#logical_clock.duration_ms", "必须是正整数（逻辑时钟总时长，毫秒）"))
        if clock.get("unit", "ms") != "ms":
            issues.append(ConfigIssue(f"{path}#logical_clock.unit", "当前仅支持 'ms' 整数毫秒逻辑时钟"))

    workload = _require_dict(issues, path, config, "workload")
    channel_names: set[str] = set()
    if workload is not None:
        if not is_int(workload.get("regular_count")) or workload["regular_count"] < 0:
            issues.append(ConfigIssue(f"{path}#workload.regular_count", "必须是非负整数"))
        tenants = workload.get("tenant_ids")
        if not isinstance(tenants, list) or not tenants or not all(isinstance(t, str) and t for t in tenants):
            issues.append(ConfigIssue(f"{path}#workload.tenant_ids", "必须是非空字符串数组"))
        channels = workload.get("channels")
        if not isinstance(channels, list) or not channels:
            issues.append(ConfigIssue(f"{path}#workload.channels", "必须是非空渠道数组"))
        else:
            seen = set()
            for idx, ch in enumerate(channels):
                cp = f"{path}#workload.channels[{idx}]"
                if not isinstance(ch, dict):
                    issues.append(ConfigIssue(cp, "渠道项必须是对象"))
                    continue
                name = ch.get("channel")
                weight = ch.get("weight")
                if not isinstance(name, str) or not name:
                    issues.append(ConfigIssue(f"{cp}.channel", "渠道标签必须是非空字符串"))
                elif name in seen:
                    issues.append(ConfigIssue(f"{cp}.channel", f"渠道标签重复：{name}"))
                else:
                    seen.add(name)
                    channel_names.add(name)
                if not is_number(weight) or weight <= 0:
                    issues.append(ConfigIssue(f"{cp}.weight", "渠道权重必须是正数"))
        pool = workload.get("unknown_channel_pool")
        if not isinstance(pool, list) or not all(isinstance(c, str) and c for c in pool):
            issues.append(ConfigIssue(f"{path}#workload.unknown_channel_pool", "必须是字符串数组"))
        elif any(c in channel_names for c in pool):
            bad = [c for c in pool if c in channel_names]
            issues.append(ConfigIssue(
                f"{path}#workload.unknown_channel_pool",
                f"未知渠道池不得与常规渠道目录重叠：{bad}（否则“未命中规则”样本不成立）"))
        if not is_int(workload.get("unknown_count")) or workload["unknown_count"] < 0:
            issues.append(ConfigIssue(f"{path}#workload.unknown_count", "必须是非负整数"))
        body_cfg = workload.get("body")
        if not isinstance(body_cfg, dict):
            issues.append(ConfigIssue(f"{path}#workload.body", "必须是对象"))
        else:
            for key in ("width_mm_range", "height_mm_range", "colors_range", "pages_range"):
                rng = body_cfg.get(key)
                if not (isinstance(rng, list) and len(rng) == 2 and
                        all(is_int(v) for v in rng) and 0 < rng[0] <= rng[1]):
                    issues.append(ConfigIssue(f"{path}#workload.body.{key}", "必须是 [min, max] 正整数区间且 min<=max"))
            dpi = body_cfg.get("resolution_dpi_options")
            if not (isinstance(dpi, list) and dpi and all(is_int(v) and v > 0 for v in dpi)):
                issues.append(ConfigIssue(f"{path}#workload.body.resolution_dpi_options", "必须是非空正整数数组"))

        probes = workload.get("scenario_probes")
        if probes is not None and not isinstance(probes, dict):
            issues.append(ConfigIssue(f"{path}#workload.scenario_probes", "必须是对象"))
        elif isinstance(probes, dict) and duration_ms:
            self_check_probes(issues, path, probes, duration_ms, channel_names)

    instances = config.get("shadow_instances")
    instance_ids: list[str] = []
    if not isinstance(instances, list) or not instances:
        issues.append(ConfigIssue(f"{path}#shadow_instances", "影子实例清单必须是非空数组"))
    else:
        seen_inst = set()
        for idx, inst in enumerate(instances):
            ip = f"{path}#shadow_instances[{idx}]"
            if not isinstance(inst, dict):
                issues.append(ConfigIssue(ip, "实例项必须是对象"))
                continue
            iid = inst.get("id")
            workers = inst.get("workers")
            if not isinstance(iid, str) or not iid:
                issues.append(ConfigIssue(f"{ip}.id", "实例 id 必须是非空字符串"))
            elif iid in seen_inst:
                issues.append(ConfigIssue(f"{ip}.id", f"影子实例 id 重复：{iid}"))
            else:
                seen_inst.add(iid)
                instance_ids.append(iid)
            if not is_int(workers) or workers <= 0:
                issues.append(ConfigIssue(f"{ip}.workers", "worker 并发数必须是正整数"))

    rules = config.get("routing_rules")
    ruled_channels: set[str] = set()
    if not isinstance(rules, list) or not rules:
        issues.append(ConfigIssue(f"{path}#routing_rules", "染色规则必须是非空数组"))
    else:
        seen_rule = set()
        for idx, rule in enumerate(rules):
            rp = f"{path}#routing_rules[{idx}]"
            if not isinstance(rule, dict):
                issues.append(ConfigIssue(rp, "规则项必须是对象"))
                continue
            rid = rule.get("id")
            if not isinstance(rid, str) or not rid:
                issues.append(ConfigIssue(f"{rp}.id", "规则 id 必须是非空字符串"))
            elif rid in seen_rule:
                issues.append(ConfigIssue(f"{rp}.id", f"规则 id 重复：{rid}"))
            else:
                seen_rule.add(rid)
            channels = rule.get("match_channels")
            if not isinstance(channels, list) or not channels or not all(isinstance(c, str) and c for c in channels):
                issues.append(ConfigIssue(f"{rp}.match_channels", "必须是非空渠道标签字符串数组"))
            else:
                for channel in channels:
                    if channel in ruled_channels:
                        issues.append(ConfigIssue(
                            f"{rp}.match_channels", f"渠道 {channel} 被多条规则声明，首条命中生效，请确认规则顺序"))
                    ruled_channels.add(channel)
            target = rule.get("instance")
            if not isinstance(target, str) or not target:
                issues.append(ConfigIssue(f"{rp}.instance", "必须声明落点影子实例 id"))
            elif instance_ids and target not in instance_ids:
                issues.append(ConfigIssue(
                    f"{rp}.instance",
                    f"染色规则 {rid or idx} 引用的实例 '{target}' 不在影子实例清单 {instance_ids} 中"))
            if not isinstance(rule.get("reason"), str) or not rule["reason"]:
                issues.append(ConfigIssue(f"{rp}.reason", "路由依据 reason 必须是非空字符串"))

    rejection = config.get("rejection")
    if not isinstance(rejection, dict):
        issues.append(ConfigIssue(f"{path}#rejection", "必须声明未命中规则的拒绝路由策略"))
    elif not isinstance(rejection.get("code"), str) or not rejection["code"]:
        issues.append(ConfigIssue(f"{path}#rejection.code", "拒绝路由 code 必须是非空字符串"))

    circuit = config.get("circuit")
    if not isinstance(circuit, dict):
        issues.append(ConfigIssue(f"{path}#circuit", "熔断/降级阈值配置缺失"))
    else:
        check_circuit(issues, path, circuit)

    capacity = config.get("capacity")
    if not isinstance(capacity, dict):
        issues.append(ConfigIssue(f"{path}#capacity", "容量汇总配置缺失"))
    else:
        if not is_int(capacity.get("window_ms")) or capacity["window_ms"] <= 0:
            issues.append(ConfigIssue(f"{path}#capacity.window_ms", "汇总时段窗口必须是正整数毫秒"))
        if not is_int(capacity.get("queue_warn")) or capacity["queue_warn"] <= 0:
            issues.append(ConfigIssue(f"{path}#capacity.queue_warn", "排队告警峰值必须是正整数"))
        if not is_number(capacity.get("latency_warn_ms")) or capacity["latency_warn_ms"] <= 0:
            issues.append(ConfigIssue(f"{path}#capacity.latency_warn_ms", "耗时告警阈值必须是正数"))

    isolation = config.get("isolation")
    if not isinstance(isolation, dict):
        issues.append(ConfigIssue(f"{path}#isolation", "隔离白名单配置缺失：必须声明 storage 白名单与租户边界"))
    else:
        whitelist = isolation.get("whitelist")
        if not isinstance(whitelist, list) or not whitelist:
            issues.append(ConfigIssue(
                f"{path}#isolation.whitelist",
                "隔离白名单缺失或为空：影子回放必须声明允许写入的存储目标模式，拒绝启动"))
        else:
            for idx, entry in enumerate(whitelist):
                wp = f"{path}#isolation.whitelist[{idx}]"
                if not isinstance(entry, dict):
                    issues.append(ConfigIssue(wp, "白名单项必须是对象"))
                    continue
                pattern = entry.get("pattern")
                if not isinstance(pattern, str) or not pattern:
                    issues.append(ConfigIssue(f"{wp}.pattern", "白名单匹配模式必须是非空字符串（如 shadow-cache://*）"))
                if entry.get("effect", "allow") not in ("allow", "deny"):
                    issues.append(ConfigIssue(f"{wp}.effect", "effect 仅支持 allow/deny"))
        if not isinstance(isolation.get("prod_storage_prefixes"), list) or not \
                all(isinstance(p, str) and p for p in isolation.get("prod_storage_prefixes", [])):
            issues.append(ConfigIssue(f"{path}#isolation.prod_storage_prefixes", "必须是字符串数组"))
        rules_boundary = isolation.get("boundary_rules")
        if not isinstance(rules_boundary, list) or not rules_boundary:
            issues.append(ConfigIssue(f"{path}#isolation.boundary_rules", "必须声明隔离边界规则数组"))

    write_routing = config.get("write_routing")
    if not isinstance(write_routing, dict):
        issues.append(ConfigIssue(f"{path}#write_routing", "写入路径路由配置缺失"))
    else:
        for mode in ("shadow", "baseline"):
            wrules = write_routing.get(mode)
            if not isinstance(wrules, list) or not wrules:
                issues.append(ConfigIssue(f"{path}#write_routing.{mode}", "必须是非空写入规则数组"))
                continue
            seen_wr = set()
            for idx, wr in enumerate(wrules):
                wp = f"{path}#write_routing.{mode}[{idx}]"
                if not isinstance(wr, dict):
                    issues.append(ConfigIssue(wp, "写入规则项必须是对象"))
                    continue
                wid = wr.get("id")
                if not isinstance(wid, str) or not wid:
                    issues.append(ConfigIssue(f"{wp}.id", "写入规则 id 必须是非空字符串"))
                elif wid in seen_wr:
                    issues.append(ConfigIssue(f"{wp}.id", f"写入规则 id 重复：{wid}"))
                else:
                    seen_wr.add(wid)
                _check_template(issues, f"{wp}.target", wr.get("target"))
                when = wr.get("when")
                if not isinstance(when, dict) or not when:
                    issues.append(ConfigIssue(f"{wp}.when", "匹配条件必须是非空对象（或使用 match_all:true）"))
                if wr.get("visibility") not in ("tenant-private", "shared"):
                    issues.append(ConfigIssue(f"{wp}.visibility", "visibility 必须是 tenant-private 或 shared"))

    baseline = config.get("baseline")
    if not isinstance(baseline, dict):
        issues.append(ConfigIssue(f"{path}#baseline", "基线版本配置缺失"))
    else:
        binst = baseline.get("instances")
        if not isinstance(binst, list) or not binst:
            issues.append(ConfigIssue(f"{path}#baseline.instances", "基线实例清单必须是非空数组"))
        else:
            seen_b = set()
            for idx, inst in enumerate(binst):
                bp = f"{path}#baseline.instances[{idx}]"
                if not isinstance(inst, dict):
                    issues.append(ConfigIssue(bp, "基线实例项必须是对象"))
                    continue
                bid = inst.get("id")
                if not isinstance(bid, str) or not bid:
                    issues.append(ConfigIssue(f"{bp}.id", "基线实例 id 必须是非空字符串"))
                elif bid in seen_b:
                    issues.append(ConfigIssue(f"{bp}.id", f"基线实例 id 重复：{bid}"))
                else:
                    seen_b.add(bid)
                if not is_int(inst.get("workers")) or inst["workers"] <= 0:
                    issues.append(ConfigIssue(f"{bp}.workers", "worker 并发数必须是正整数"))
        if baseline.get("routing_strategy") != "round_robin":
            issues.append(ConfigIssue(f"{path}#baseline.routing_strategy", "当前仅支持 round_robin"))

    diff = config.get("diff")
    if not isinstance(diff, dict):
        issues.append(ConfigIssue(f"{path}#diff", "比对配置缺失"))
    else:
        fields = diff.get("compare_fields")
        if not isinstance(fields, list) or not fields or not all(isinstance(f, str) for f in fields):
            issues.append(ConfigIssue(f"{path}#diff.compare_fields", "必须是非空字段名数组"))
        else:
            unknown = [f for f in fields if f not in COMPARABLE_FIELDS]
            if unknown:
                issues.append(ConfigIssue(
                    f"{path}#diff.compare_fields",
                    f"不支持的比对字段 {unknown}，可选 {sorted(COMPARABLE_FIELDS)}"))

    injections_ref = config.get("injections_file")
    if not isinstance(injections_ref, str) or not injections_ref:
        issues.append(ConfigIssue(f"{path}#injections_file", "必须声明注入脚本 JSON 文件路径"))
    return issues


def check_circuit(issues: list, path: str, circuit: dict):
    cp = f"{path}#circuit"
    if not is_int(circuit.get("metric_window_ms")) or circuit["metric_window_ms"] <= 0:
        issues.append(ConfigIssue(f"{cp}.metric_window_ms", "指标滑动窗口必须是正整数毫秒"))
    if not is_int(circuit.get("min_samples")) or circuit["min_samples"] <= 0:
        issues.append(ConfigIssue(f"{cp}.min_samples", "错误率判定最小样本数必须是正整数"))
    if not is_int(circuit.get("recovery_ms")) or circuit["recovery_ms"] < 0:
        issues.append(ConfigIssue(f"{cp}.recovery_ms", "恢复时长必须是非负整数毫秒（逻辑时钟）"))
    if not is_int(circuit.get("half_open_probes")) or circuit["half_open_probes"] <= 0:
        issues.append(ConfigIssue(f"{cp}.half_open_probes", "半开探针数必须是正整数"))
    for level in ("degrade", "open"):
        block = circuit.get(level)
        if not isinstance(block, dict):
            issues.append(ConfigIssue(f"{cp}.{level}", "阈值块缺失，必须包含 error_rate 与 inflight"))
            continue
        rate = block.get("error_rate")
        inflight = block.get("inflight")
        if not is_number(rate) or not (0 < rate <= 1):
            issues.append(ConfigIssue(f"{cp}.{level}.error_rate", "错误率阈值必须在 (0, 1] 区间"))
        if not is_int(inflight) or inflight <= 0:
            issues.append(ConfigIssue(f"{cp}.{level}.inflight", "在途数阈值必须是正整数"))
    deg = circuit.get("degrade") if isinstance(circuit.get("degrade"), dict) else {}
    opn = circuit.get("open") if isinstance(circuit.get("open"), dict) else {}
    if is_number(deg.get("error_rate")) and is_number(opn.get("error_rate")):
        if opn["error_rate"] < deg["error_rate"]:
            issues.append(ConfigIssue(
                f"{cp}.open.error_rate",
                f"熔断错误率阈值 {opn['error_rate']} 不得低于降级阈值 {deg['error_rate']}"))
    if is_int(deg.get("inflight")) and is_int(opn.get("inflight")):
        if opn["inflight"] < deg["inflight"]:
            issues.append(ConfigIssue(
                f"{cp}.open.inflight",
                f"熔断在途阈值 {opn['inflight']} 不得低于降级阈值 {deg['inflight']}"))


def self_check_probes(issues: list, path: str, probes: dict, duration_ms: int,
                     channel_names: set[str]):
    pp = f"{path}#workload.scenario_probes"
    pw = probes.get("prod_write")
    if isinstance(pw, dict):
        for t in pw.get("at_ms", []):
            if not is_int(t) or not (0 <= t <= duration_ms):
                issues.append(ConfigIssue(f"{pp}.prod_write.at_ms", f"注入/样本时刻 {t!r} 越界，须在 [0,{duration_ms}] 内"))
        if pw.get("channel") not in channel_names:
            issues.append(ConfigIssue(f"{pp}.prod_write.channel", "样本渠道必须在 workload.channels 目录中"))
    ct = probes.get("cross_tenant")
    if isinstance(ct, dict):
        for t in ct.get("at_ms", []):
            if not is_int(t) or not (0 <= t <= duration_ms):
                issues.append(ConfigIssue(f"{pp}.cross_tenant.at_ms", f"样本时刻 {t!r} 越界，须在 [0,{duration_ms}] 内"))
        if ct.get("channel") not in channel_names:
            issues.append(ConfigIssue(f"{pp}.cross_tenant.channel", "样本渠道必须在 workload.channels 目录中"))
    for name in ("overload_burst", "error_burst"):
        burst = probes.get(name)
        if burst is None:
            continue
        bp = f"{pp}.{name}"
        if not isinstance(burst, dict):
            issues.append(ConfigIssue(bp, "洪峰样本必须是对象"))
            continue
        if not is_int(burst.get("count")) or burst["count"] <= 0:
            issues.append(ConfigIssue(f"{bp}.count", "洪峰请求数必须是正整数"))
        start = burst.get("start_ms")
        span = burst.get("span_ms")
        if not is_int(start) or start < 0:
            issues.append(ConfigIssue(f"{bp}.start_ms", "起始时刻必须是非负整数"))
        if not is_int(span) or span <= 0:
            issues.append(ConfigIssue(f"{bp}.span_ms", "跨度必须是正整数"))
        if is_int(start) and is_int(span) and start + span > duration_ms:
            issues.append(ConfigIssue(
                f"{bp}.start_ms/span_ms",
                f"洪峰窗口 [{start},{start + span}) 超出逻辑时长 [0,{duration_ms}]"))
        if burst.get("channel") not in channel_names:
            issues.append(ConfigIssue(f"{bp}.channel", "洪峰渠道必须在 workload.channels 目录中"))
        tenants = burst.get("tenant_ids")
        if not isinstance(tenants, list) or not tenants:
            issues.append(ConfigIssue(f"{bp}.tenant_ids", "必须是非空租户数组"))


def validate_injections(data: dict, config: dict, config_path: Path) -> list[ConfigIssue]:
    """校验注入脚本：实例引用、时刻越界、延迟/错误率合法性。"""
    issues: list[ConfigIssue] = []
    ref = config.get("injections_file")
    script_path = (config_path.parent / ref).resolve() if isinstance(ref, str) else None
    if script_path is None:
        return issues  # 主配置校验已报告 injections_file 缺失
    if not script_path.exists():
        issues.append(ConfigIssue(str(script_path), f"注入脚本文件不存在（由 {config_path.name}#injections_file 声明）"))
        return issues

    instances = {inst.get("id") for inst in config.get("shadow_instances", []) if isinstance(inst, dict)}
    duration_ms = config.get("logical_clock", {}).get("duration_ms")
    injections = data.get("injections") if isinstance(data, dict) else None
    if not isinstance(injections, list):
        issues.append(ConfigIssue(f"{script_path}#injections", "注入脚本必须包含 injections 数组"))
        return issues
    seen = set()
    for idx, inj in enumerate(injections):
        ip = f"{script_path}#injections[{idx}]"
        if not isinstance(inj, dict):
            issues.append(ConfigIssue(ip, "注入项必须是对象"))
            continue
        iid = inj.get("id")
        if not isinstance(iid, str) or not iid:
            issues.append(ConfigIssue(f"{ip}.id", "注入脚本条目 id 必须是非空字符串"))
        elif iid in seen:
            issues.append(ConfigIssue(f"{ip}.id", f"注入条目 id 重复：{iid}"))
        else:
            seen.add(iid)
        target = inj.get("instance")
        if not isinstance(target, str) or not target:
            issues.append(ConfigIssue(f"{ip}.instance", "必须声明被注入的影子实例 id"))
        elif target not in instances:
            issues.append(ConfigIssue(
                f"{ip}.instance",
                f"注入目标 '{target}' 不在影子实例清单 {sorted(i for i in instances if i)} 中；"
                "注入只允许作用于影子侧实例"))
        start = inj.get("start_ms")
        duration = inj.get("duration_ms")
        if not is_int(start) or start < 0:
            issues.append(ConfigIssue(f"{ip}.start_ms", "注入开始时刻必须是非负整数毫秒"))
        if not is_int(duration) or duration <= 0:
            issues.append(ConfigIssue(f"{ip}.duration_ms", "注入持续时长必须是正整数毫秒"))
        if is_int(start) and is_int(duration) and is_int(duration_ms):
            if start + duration > duration_ms:
                issues.append(ConfigIssue(
                    f"{ip}.start_ms+duration_ms",
                    f"注入窗口 [{start},{start + duration}) 越界：逻辑时钟总时长为 {duration_ms}ms"))
        delay = inj.get("extra_delay_ms", 0)
        if not is_int(delay) or delay < 0:
            issues.append(ConfigIssue(f"{ip}.extra_delay_ms", "额外延迟必须是非负整数毫秒"))
        rate = inj.get("error_rate", 0.0)
        if not is_number(rate) or not (0 <= rate <= 1):
            issues.append(ConfigIssue(f"{ip}.error_rate", "错误率必须在 [0, 1] 区间"))
    return issues


class LoadedConfig:
    """校验通过后的配置束。"""

    def __init__(self, config: dict, injections: list[dict], config_path: Path,
                 injections_path: Path | None, config_sha256: str):
        self.config = config
        self.injections = injections
        self.config_path = config_path
        self.config_dir = config_path.parent
        self.injections_path = injections_path
        self.config_sha256 = config_sha256

    @property
    def seed(self) -> int:
        return int(self.config["seed"])

    @property
    def duration_ms(self) -> int:
        return int(self.config["logical_clock"]["duration_ms"])


def load_config(config_path: str | Path) -> LoadedConfig:
    """加载并完整校验主配置 + 注入脚本；失败抛 ConfigValidationError。"""
    path = Path(config_path).resolve()
    config = read_json(path)
    issues = validate_config(config, path)

    injections_data = None
    injections_path = None
    ref = config.get("injections_file")
    if isinstance(ref, str) and not any("injections_file" in i.path for i in issues):
        injections_path = (path.parent / ref).resolve()
        if injections_path.exists():
            injections_data = read_json(injections_path)
            issues.extend(validate_injections(injections_data, config, path))
        else:
            issues.append(ConfigIssue(str(injections_path),
                                      f"注入脚本文件不存在（由 {path.name}#injections_file 声明）"))
    elif isinstance(ref, str):
        injections_path = (path.parent / ref).resolve()

    if issues:
        raise ConfigValidationError(issues)

    injections = []
    if isinstance(injections_data, dict):
        injections = list(injections_data.get("injections", []))
    canonical = json.dumps(config, sort_keys=True, ensure_ascii=False).encode("utf-8")
    sha = hashlib.sha256(canonical).hexdigest()
    return LoadedConfig(config, injections, path, injections_path, sha)


def validate_only(config_path: str | Path) -> dict:
    """供 `validate` 命令使用：返回校验摘要；失败抛 ConfigValidationError。"""
    loaded = load_config(config_path)
    cfg = loaded.config
    return {
        "ok": True,
        "config_path": str(loaded.config_path),
        "config_sha256": loaded.config_sha256,
        "seed": loaded.seed,
        "duration_ms": loaded.duration_ms,
        "shadow_instances": [i["id"] for i in cfg["shadow_instances"]],
        "routing_rule_count": len(cfg["routing_rules"]),
        "whitelist_patterns": [w["pattern"] for w in cfg["isolation"]["whitelist"]],
        "injection_script": str(loaded.injections_path) if loaded.injections_path else None,
        "injection_count": len(loaded.injections),
        "injection_targets": sorted({inj["instance"] for inj in loaded.injections}),
    }
