"""固定种子生成工单流、台账更新、状态回填与查询请求样本（纯标准库）。"""

import json
import os
import random

BUILDINGS = ["1栋", "2栋", "3栋"]
FACILITY_TYPES = ["电梯", "水泵", "消防"]
STATUSES = ["待派单", "处理中", "已完工", "已回访"]
WORKERS = ["W01", "W02", "W03", "W04"]


def make_template_key(template):
    return (
        f"{template['building']}|{template['facility_type']}|"
        f"{int(template['time_start']):06d}|{int(template['time_end']):06d}"
    )


def load_config(config_path="config.json"):
    with open(config_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def generate_facilities(cfg, rng):
    facilities = []
    for idx in range(cfg["facility_count"]):
        building = BUILDINGS[idx % len(BUILDINGS)]
        ftype = FACILITY_TYPES[(idx // len(BUILDINGS)) % len(FACILITY_TYPES)]
        room = f"{building}-{rng.randint(101, 199)}室"
        facilities.append(
            {
                "facility_id": f"F{idx + 1:03d}",
                "building": building,
                "room": room,
                "facility_type": ftype,
                "ledger_version": 1,
            }
        )
    return facilities


def generate_tickets(cfg, rng, facilities):
    tickets = []
    base_time = 100
    for idx in range(cfg["ticket_count"]):
        facility = facilities[rng.randrange(len(facilities))]
        report_time = base_time + rng.randrange(cfg["time_span"])
        tickets.append(
            {
                "ticket_id": f"T{idx + 1:04d}",
                "building": facility["building"],
                "room": facility["room"],
                "facility_type": facility["facility_type"],
                "report_time": report_time,
                "status": rng.choice(STATUSES[:2]),
                "worker_id": rng.choice(WORKERS),
                "facility_id": facility["facility_id"],
                "ledger_version": 1,
            }
        )
    tickets.sort(key=lambda item: (item["report_time"], item["ticket_id"]))
    return tickets


def _template_ticket_ids(templates, tickets):
    covered_ids = set()
    for template in templates:
        for ticket in tickets:
            if (
                ticket["building"] == template["building"]
                and ticket["facility_type"] == template["facility_type"]
                and template["time_start"] <= ticket["report_time"] <= template["time_end"]
            ):
                covered_ids.add(ticket["ticket_id"])
    return covered_ids


def _template_facility_ids(templates, tickets):
    covered_ids = set()
    for template in templates:
        for ticket in tickets:
            if (
                ticket["building"] == template["building"]
                and ticket["facility_type"] == template["facility_type"]
                and template["time_start"] <= ticket["report_time"] <= template["time_end"]
            ):
                covered_ids.add(ticket["facility_id"])
    return covered_ids


def generate_status_events(cfg, rng, tickets, templates, active_keys=None):
    if active_keys is not None:
        active_templates = [
            template
            for template in templates
            if make_template_key(template) in active_keys
        ]
        covered_ids = _template_ticket_ids(active_templates, tickets)
    else:
        covered_ids = _template_ticket_ids(templates, tickets)
    covered = [ticket for ticket in tickets if ticket["ticket_id"] in covered_ids]
    pool = covered if len(covered) >= cfg["status_event_count"] else tickets
    chosen = [pool[index % len(pool)] for index in range(cfg["status_event_count"])]
    events = []
    for idx, ticket in enumerate(chosen):
        new_status = rng.choice(STATUSES[2:])
        events.append(
            {
                "event_id": f"SE{idx + 1:03d}",
                "event_type": "status",
                "event_time": 260 + idx * 5,
                "ticket_id": ticket["ticket_id"],
                "new_status": new_status,
            }
        )
    return events


def generate_facility_events(
    cfg, rng, facilities, tickets, templates, active_keys=None
):
    if active_keys is not None:
        active_templates = [
            template
            for template in templates
            if make_template_key(template) in active_keys
        ]
        covered_pairs = _template_facility_ids(active_templates, tickets)
    else:
        covered_pairs = _template_facility_ids(templates, tickets)
    covered = [item for item in facilities if item["facility_id"] in covered_pairs]
    pool = covered if len(covered) >= cfg["facility_event_count"] else facilities
    chosen = [
        pool[index % len(pool)] for index in range(cfg["facility_event_count"])
    ]
    events = []
    for idx, facility in enumerate(chosen):
        events.append(
            {
                "event_id": f"FE{idx + 1:03d}",
                "event_type": "facility",
                "event_time": 270 + idx * 7,
                "facility_id": facility["facility_id"],
                "old_version": 1,
                "new_version": 2 + idx,
            }
        )
    return events


def build_query_templates(cfg, rng):
    templates = []
    t0 = 90
    pairs = [
        (building, ftype)
        for building in BUILDINGS
        for ftype in FACILITY_TYPES
    ]
    rng.shuffle(pairs)
    for building, ftype in pairs[: cfg["template_count"]]:
        start = t0 + rng.randrange(0, cfg["time_bucket"])
        end = start + cfg["time_bucket"]
        templates.append(
            {
                "building": building,
                "facility_type": ftype,
                "time_start": start,
                "time_end": end,
            }
        )
    return templates


def simulate_active_keys(cfg, queries):
    access_count = {}
    last_access = {}
    active = set()
    clock = 0
    for request in queries:
        if request.get("phase") != "initial":
            continue
        clock += 1
        key = make_template_key(request)
        if key not in active:
            active.add(key)
            access_count[key] = 1
        else:
            access_count[key] += 1
        last_access[key] = clock
        if len(active) > cfg["cache_capacity"]:
            victim = sorted(
                active,
                key=lambda item: (
                    access_count[item],
                    last_access[item],
                    item,
                ),
            )[0]
            active.remove(victim)
            access_count.pop(victim, None)
            last_access.pop(victim, None)
    return active


def expand_queries(cfg, rng, templates):
    requests = []
    seq = 0
    for _round in range(cfg["query_rounds"]):
        ordered = list(templates)
        rng.shuffle(ordered)
        for template in ordered:
            seq += 1
            requests.append(
                {
                    "request_id": f"Q{seq:04d}",
                    "phase": "initial",
                    "request_time": 200 + seq,
                    **template,
                }
            )
    extras = [rng.choice(templates) for _ in range(cfg["extra_queries"])]
    for template in extras:
        seq += 1
        requests.append(
            {
                "request_id": f"Q{seq:04d}",
                "phase": "extra",
                "request_time": 200 + seq,
                **template,
            }
        )
    return requests


def main():
    cfg = load_config()
    rng = random.Random(cfg["seed"])
    data_dir = cfg["data_dir"]
    os.makedirs(data_dir, exist_ok=True)

    facilities = generate_facilities(cfg, rng)
    tickets = generate_tickets(cfg, rng, facilities)
    templates = build_query_templates(cfg, rng)
    queries = expand_queries(cfg, rng, templates)
    active_keys = simulate_active_keys(cfg, queries)
    status_events = generate_status_events(
        cfg, rng, tickets, templates, active_keys
    )
    facility_events = generate_facility_events(
        cfg, rng, facilities, tickets, templates, active_keys
    )

    write_jsonl(os.path.join(data_dir, "facilities.jsonl"), facilities)
    write_jsonl(os.path.join(data_dir, "tickets.jsonl"), tickets)
    write_jsonl(os.path.join(data_dir, "events_status.jsonl"), status_events)
    write_jsonl(os.path.join(data_dir, "events_facility.jsonl"), facility_events)
    write_jsonl(os.path.join(data_dir, "queries.jsonl"), queries)

    print(
        f"样本生成完成: 设施 {len(facilities)} 条, 工单 {len(tickets)} 条, "
        f"状态事件 {len(status_events)} 条, 台账事件 {len(facility_events)} 条, "
        f"查询请求 {len(queries)} 条, 规范化查询键 {len(templates)} 个"
    )


if __name__ == "__main__":
    main()
