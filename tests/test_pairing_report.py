from craft_adjudication.pairing import pair_group


def test_pair_markers_cover_single_rejected_and_paired(pipeline):
    markers = {group["process_id"]: group for group in pipeline.pair_groups}
    assert markers["P01"]["marker"] == "UNPAIRABLE_SINGLE_ACCEPTED"
    assert markers["P04"]["marker"] == "UNPAIRABLE_ALL_REJECTED"
    for process_id in ("P02", "P03", "P05"):
        group = markers[process_id]
        assert group["marker"] == "PAIRED"
        assert len(group["pairs"]) == 1


def test_pairs_are_traceable_and_strictly_ranked(pipeline):
    for group in pipeline.pair_groups:
        for pair in group["pairs"]:
            basis = pair["winning_basis"]
            assert basis["winner_score"] > basis["loser_score"]
            assert pair["process_id"] == group["process_id"]
            assert pair["winner_adapter_id"].startswith("AD_")
            assert pair["loser_adapter_id"].startswith("AD_")


def test_no_cross_group_borrowing(pipeline):
    ids = {
        pair["winner_candidate_id"]
        for group in pipeline.pair_groups
        for pair in group["pairs"]
    }
    for candidate_id in ids:
        process_id = candidate_id.split("-")[-1]
        owner = next(
            group
            for group in pipeline.pair_groups
            if any(
                pair["winner_candidate_id"] == candidate_id
                for pair in group["pairs"]
            )
        )
        assert owner["process_id"] == process_id


def test_report_admission_and_review_traceability(pipeline):
    report = pipeline.report
    assert report["adapter_stats"]["AD_A"]["merge_verdict"] == "ALLOW_MERGE"
    for adapter_id in ("AD_B", "AD_C", "AD_D"):
        stats = report["adapter_stats"][adapter_id]
        assert stats["merge_verdict"] == "HOLD_FOR_REVIEW"
        for entry in stats["manual_review"]:
            assert entry["process_id"]
            assert entry["candidate_id"]
            assert entry["evidence_locations"]


def test_empty_group_never_pairs():
    group = pair_group("PX", [])
    assert group["marker"] == "UNPAIRABLE_ALL_REJECTED"
    assert group["pairs"] == []
