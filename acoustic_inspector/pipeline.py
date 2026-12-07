"""End-to-end analysis pipeline orchestration."""

from .cause_ranking import rank_causes
from .detection import detect_regions
from .evaluation import evaluate
from .matching import match_regions
from .reference_locator import compare_with_main, locate_and_score
from .registration import register_survey


def run_analysis(survey, db_conn=None):
    """Run the full offline analysis on one survey map."""
    registration = register_survey(survey)
    regions = detect_regions(registration.maps)
    matches = match_regions(regions, survey["components"])
    rankings, retests = rank_causes(regions, matches)
    evaluation = evaluate(
        regions,
        matches,
        survey["ground_truth"]["defects"],
        survey["measurement_points"],
    )
    reference_results = locate_and_score(registration.maps, survey["components"])
    cross_check = compare_with_main(regions, matches, reference_results)

    result = {
        "room_id": survey["room_id"],
        "batch_id": survey["batch_id"],
        "registration": {
            "transform": registration.transform,
            "stats": registration.stats,
            "outliers": registration.outliers,
            "residuals": registration.residuals,
        },
        "regions": regions,
        "matches": matches,
        "cause_rankings": rankings,
        "retest_suggestions": retests,
        "evaluation": evaluation,
        "reference_cross_check": cross_check,
    }
    if db_conn is not None:
        result["run_id"] = save_result(db_conn, survey, result)
    return result


def save_result(db_conn, survey, result):
    from .storage import save_run

    return save_run(
        db_conn,
        survey,
        result["regions"],
        result["matches"],
        result["cause_rankings"],
        result["retest_suggestions"],
    )
