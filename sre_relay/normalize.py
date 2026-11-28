"""把多源原始记录归一为统一事件模型，并补全业务域与上下游归属。"""

from .topology import SERVICES, SHARED_BASE_SERVICES


SOURCE_FIELDS = {
    "nms": ("alert_id", "service", "interface", "logical_clock", "severity", "label"),
    "agent": ("id", "svc", "api", "ts", "level", "msg"),
    "log": ("event_id", "target", None, "clock", "sev", "text"),
}


def _extract(record):
    source = record.get("source", "nms")
    if source == "nms":
        return (record["alert_id"], record["service"], record["interface"],
                record["logical_clock"], record["severity"], record["label"])
    if source == "agent":
        return (record["id"], record["svc"], record["api"],
                record["ts"], record["level"], record["msg"])
    service, interface = record["target"].split(":", 1)
    return (record["event_id"], service, interface,
            record["clock"], record["sev"], record["text"])


def normalize(records, topo):
    """返回 (统一事件列表, 冲突清单)。冲突事件仍保留在事件列表中，不会被丢弃。"""
    events = []
    conflicts = []
    for record in records:
        event_id, service, interface, clock, severity, label = _extract(record)
        known = service in SERVICES
        raw_domains = list(SERVICES[service]["domains"]) if known else []
        domains = [f"shared:{domain}" for domain in raw_domains] if raw_domains == ["shared"] \
            else raw_domains
        is_shared_base = known and service in SHARED_BASE_SERVICES
        valid_interface = known and interface in SERVICES[service]["interfaces"]
        upstream = list(topo["upstream"].get(service, [])) if known else []
        downstream = list(topo["downstream"].get(service, [])) if known else []

        event = {
            "event_id": event_id,
            "service": service,
            "interface": interface,
            "logical_clock": int(clock),
            "severity": severity,
            "severity_value": 0,
            "label": label,
            "source": record.get("source", "nms"),
            "domains": domains,
            "known_service": known,
            "valid_interface": valid_interface,
            "shared_base": is_shared_base,
            "upstream": upstream,
            "downstream": downstream,
        }
        events.append(event)

        conflict_kinds = []
        if not known:
            conflict_kinds.append("missing_attribution:service_unknown")
        elif not domains and not is_shared_base:
            conflict_kinds.append("missing_attribution:no_domain")
        elif len(domains) > 1:
            conflict_kinds.append("multi_domain")
        if known and not valid_interface:
            conflict_kinds.append("missing_attribution:interface_unknown")
        if conflict_kinds:
            conflicts.append({
                "event_id": event_id,
                "service": service,
                "interface": interface,
                "declared_domains": domains,
                "conflict_kinds": conflict_kinds,
                "action": "retained_for_processing",
            })

    # 按逻辑时刻排列，同时刻用事件标识保证确定性。
    events.sort(key=lambda item: (item["logical_clock"], item["event_id"]))
    conflicts.sort(key=lambda item: item["event_id"])
    return events, conflicts


def primary_domain(event):
    """返回事件的主业务域；无唯一归属时用显式占位，不允许静默猜测。"""
    domains = event["domains"]
    if event.get("shared_base"):
        return "shared:base"
    if len(domains) == 1 and domains[0] not in ("shared",):
        return domains[0]
    if len(domains) == 1 or (not domains and event.get("shared_base")):
        return f"shared:{domains[0]}" if domains else "shared:base"
    if not domains and not event.get("shared_base"):
        return "__unattributed__"
    return "__conflict_multi_domain__"
