"""验收：标注真值逐簇比对、跨域无依赖护栏、全量与续算一致性。"""


def _membership_map(clusters):
    mapping = {}
    for cluster in clusters:
        if cluster["member_count"] >= 2:
            mapping[frozenset(cluster["members"])] = cluster["final_cluster_id"]
    return mapping


def verify_clusters(result, ground_truth):
    checks = []
    actual = _membership_map(result["clusters"])
    expected_sets = [
        frozenset(incident["members"]) for incident in ground_truth["incidents"]
    ]

    checks.append({
        "item": "合格簇数量与真值故障数一致",
        "expected": len(expected_sets),
        "actual": len(actual),
        "passed": len(actual) == len(expected_sets),
    })
    for expected in expected_sets:
        checks.append({
            "item": f"成员集合匹配 {sorted(expected)}",
            "expected": sorted(expected),
            "actual": sorted(expected) if expected in actual else None,
            "passed": expected in actual,
        })

    root_by_cluster = {item["cluster_id"]: item for item in result["root_cause_results"]}
    cluster_by_members = {
        frozenset(cluster["members"]): cluster["final_cluster_id"]
        for cluster in result["clusters"] if cluster["member_count"] >= 2
    }

    def interface_compatible(expected_interface, actual_interface):
        return (
            expected_interface == "*"
            or actual_interface == "*"
            or expected_interface == actual_interface
        )

    for incident in ground_truth["incidents"]:
        cid = cluster_by_members.get(frozenset(incident["members"]))
        root_info = root_by_cluster.get(cid)
        actual_ranking = [
            [item["service"], item["interface"]] for item in root_info["candidates"]
            if item["ranking_basis"] == "direct_alert"
        ]
        expected_ranking = incident["root_ranking"]
        actual_prefix = actual_ranking[:len(expected_ranking)]
        prefix_ok = len(actual_prefix) == len(expected_ranking) and all(
            actual_pair[0] == expected_pair[0]
            and interface_compatible(expected_pair[1], actual_pair[1])
            for actual_pair, expected_pair in zip(actual_prefix, expected_ranking)
        )
        checks.append({
            "item": f"根因排序匹配 {incident['incident_id']}",
            "expected": expected_ranking,
            "actual": actual_ranking[:len(expected_ranking)],
            "passed": prefix_ok,
        })
        checks.append({
            "item": f"歧义标记匹配 {incident['incident_id']}",
            "expected": incident["ambiguous"],
            "actual": root_info["ambiguous"],
            "passed": root_info["ambiguous"] == incident["ambiguous"],
        })
        if incident["ambiguous"]:
            direct_tie = [
                pair for pair in root_info["ambiguity_tie"]
                if any(
                    candidate["ranking_basis"] == "direct_alert"
                    and [candidate["service"], candidate["interface"]] == pair
                    for candidate in root_info["candidates"]
                )
            ]
            tie_ok = sorted(map(tuple, direct_tie)) == \
                sorted(map(tuple, incident["ambiguity_tie"]))
            checks.append({
                "item": f"歧义候选集合匹配 {incident['incident_id']}",
                "expected": incident["ambiguity_tie"],
                "actual": root_info["ambiguity_tie"],
                "passed": tie_ok,
            })
    return checks


def verify_suppression(result, ground_truth):
    checks = []
    suppressed = {item["suppressed_event_id"] for item in result["suppression_records"]}

    for event_id, info in ground_truth["duplicates"].items():
        record = next(
            (item for item in result["suppression_records"]
             if item["suppressed_event_id"] == event_id),
            None,
        )
        checks.append({
            "item": f"重复告警被抑制 {event_id}",
            "expected": info["kept"],
            "actual": record["kept_event_id"] if record else None,
            "passed": bool(record) and record["kept_event_id"] == info["kept"],
        })

    adversarial = set(ground_truth["adversarial_pair"])
    checks.append({
        "item": "跨域无依赖对抗样本未被抑制",
        "expected": [],
        "actual": sorted(suppressed & adversarial),
        "passed": not (suppressed & adversarial),
    })

    rejected_pairs = {tuple(item["pair"]) for item in result["guard_rejections"]}
    guard_hit = any(
        set(pair) == adversarial for pair in rejected_pairs
    )
    checks.append({
        "item": "跨域无依赖对抗样本进入护栏审计",
        "expected": sorted(adversarial),
        "actual": sorted(adversarial) if guard_hit else None,
        "passed": guard_hit,
    })

    for record in result["suppression_records"]:
        domains = None
        for rejection in result["guard_rejections"]:
            if set(rejection["pair"]) == {
                record["suppressed_event_id"], record["kept_event_id"]
            }:
                domains = rejection
        checks.append({
            "item": f"抑制记录具备策略/时间/路径依据 {record['suppressed_event_id']}",
            "expected": True,
            "actual": bool(record["strategy"] and record["time_basis"]
                          and record["dependency_path"]),
            "passed": bool(record["strategy"] and record["time_basis"]
                           and record["dependency_path"]) and domains is None,
        })
    return checks


def verify_partition(result):
    partition = result["partition"]
    all_ids = {event["event_id"] for event in result["normalized_events"]}
    suppressed = set(partition["suppressed_ids"])
    representatives = set(partition["reduced_representative_ids"])
    independent = set(partition["independent_ids"])
    return [
        {
            "item": "同一告警不重复归属",
            "expected": 0,
            "actual": len((suppressed | representatives) & independent),
            "passed": not ((suppressed | representatives) & independent),
        },
        {
            "item": "分区覆盖全部告警",
            "expected": len(all_ids),
            "actual": len(suppressed | representatives | independent),
            "passed": (suppressed | representatives | independent) == all_ids,
        },
    ]


def verify_resume(full_result, resume_result):
    def cluster_signature(result):
        return sorted(
            (sorted(cluster["members"]), cluster["merge_chain"],
             cluster["internal_lower_bound"])
            for cluster in result["clusters"]
        )

    same_clusters = cluster_signature(full_result) == cluster_signature(resume_result)
    same_merge_log = full_result["merge_log"] == resume_result["merge_log"]
    same_root = full_result["root_cause_results"] == resume_result["root_cause_results"]
    same_suppression = full_result["suppression_records"] == resume_result["suppression_records"]
    return [
        {"item": "续算逐簇成员与合并链一致", "passed": same_clusters,
         "expected": True, "actual": same_clusters},
        {"item": "续算合并轮次一致", "passed": same_merge_log,
         "expected": True, "actual": same_merge_log},
        {"item": "续算根因排序一致", "passed": same_root,
         "expected": True, "actual": same_root},
        {"item": "续算抑制清单一致", "passed": same_suppression,
         "expected": True, "actual": same_suppression},
    ]


def all_checks(full_result, resume_result, ground_truth):
    checks = []
    conflict_ids = {item["event_id"] for item in full_result["attribution_conflicts"]}
    expected_conflicts = set(
        ground_truth["conflicts"]["multi_domain"]
        + ground_truth["conflicts"]["missing_attribution"]
    )
    checks.append({
        "item": "多业务域与归属缺失冲突清单完整且未被丢弃",
        "expected": sorted(expected_conflicts),
        "actual": sorted(conflict_ids),
        "passed": conflict_ids == expected_conflicts,
    })
    checks.extend(verify_clusters(full_result, ground_truth))
    checks.extend(verify_suppression(full_result, ground_truth))
    checks.extend(verify_partition(full_result))
    checks.extend(verify_resume(full_result, resume_result))
    return checks
