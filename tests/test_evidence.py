from craft_adjudication.adjudication import judge_candidate
from craft_adjudication.evidence import build_step_evidence, build_term_evidence
from craft_adjudication.generator import generate_package
from craft_adjudication.models import Candidate
from craft_adjudication.terminology import DOMAINS, build_lexicon


def _package():
    return generate_package()


def _judgment(package, candidate_id):
    sample_map = package.sample_map()
    candidate = next(
        item for item in package.candidates if item.candidate_id == candidate_id
    )
    return judge_candidate(candidate, sample_map[candidate.process_id])


def test_ceramic_xihuo_is_misuse_with_position_and_pair():
    package = _package()
    judgment = _judgment(package, "AD_B-P01")
    assert judgment["decision"] == "REJECT"
    pair = judgment["term_evidence"]["misuse_pairs"][0]
    assert pair["wrong"] == "熄火"
    assert pair["expected"] == "焖火"
    assert pair["start"] < pair["end"]
    assert judgment["candidate_text"][pair["start"] : pair["end"]] == "熄火"
    assert pair["legal_in_other_domains"] == []


def test_cross_domain_surface_resolved_by_own_domain():
    # 焖火 is canonical in ceramic, but a misuse in metal.
    metal_lexicon = build_lexicon("metal")
    ceramic_lexicon = build_lexicon("ceramic")
    assert "焖火" in metal_lexicon.misuses
    assert "焖火" in ceramic_lexicon.canonical
    package = _package()
    sample = package.sample_map()["P02"]
    candidate = Candidate(
        candidate_id="X-P02",
        adapter_id="AD_X",
        process_id="P02",
        text="使用热处理炉焖火，升温软化金属；使用冷却槽淬火，快速冷却强化。",
    )
    evidence = build_term_evidence(candidate, sample)
    assert evidence.misuse_hits == 1
    assert evidence.misuse_pairs[0]["wrong"] == "焖火"
    legal = evidence.misuse_pairs[0]["legal_in_other_domains"]
    assert any(item["domain"] == "ceramic" for item in legal)


def test_merged_sentence_still_detects_two_steps():
    package = _package()
    judgment = _judgment(package, "AD_C-P03")
    step = judgment["step_evidence"]
    assert step["merge_detected"] is True
    assert step["missing_seq"] == []
    assert step["step_completeness"] == 1.0
    assert judgment["decision"] == "ACCEPT"


def test_order_inversion_records_adjacent_pair():
    package = _package()
    judgment = _judgment(package, "AD_C-P02")
    inversions = judgment["step_evidence"]["order_inversions"]
    assert inversions == [
        {
            "text_position": "相邻两句",
            "first_written_seq": 3,
            "second_written_seq": 4,
            "truth_expected_order": "3应排在4之后",
            "inversion_pair": [4, 3],
            "adjacent_in_truth": True,
        }
    ]
    assert judgment["decision"] == "REJECT"


def test_extra_step_outside_truth_is_flagged():
    package = _package()
    judgment = _judgment(package, "AD_D-P02")
    extras = judgment["step_evidence"]["extra_steps"]
    assert len(extras) == 1
    assert extras[0]["phrase"] == DOMAINS["metal"].extra_step_phrase
    assert "R_STEP_EXTRA" in [
        reason["reason_code"] for reason in judgment["reject_reasons"]
    ]


def test_soften_lowers_term_coverage_but_keeps_steps():
    package = _package()
    judgment = _judgment(package, "AD_B-P05")
    assert judgment["term_evidence"]["term_coverage"] == 0.75
    assert judgment["step_evidence"]["step_completeness"] == 1.0
    assert judgment["decision"] == "ACCEPT"


def test_domain_lexicons_are_surface_conflict_free():
    for domain in DOMAINS:
        lexicon = build_lexicon(domain)
        surfaces = (
            list(lexicon.canonical)
            + list(lexicon.aliases)
            + list(lexicon.misuses)
        )
        assert len(surfaces) == len(set(surfaces))


def test_step_keyword_detection_independent_of_punctuation():
    package = _package()
    sample = package.sample_map()["P03"]
    candidate = Candidate(
        candidate_id="Z-P03",
        adapter_id="AD_Z",
        process_id="P03",
        text="".join(step.truth_sentence for step in sample.steps),
    )
    evidence = build_step_evidence(candidate, sample)
    assert evidence.missing_seq == []
    assert evidence.step_completeness == 1.0
