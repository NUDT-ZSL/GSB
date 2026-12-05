"""Fast unit check for the E_GEOM business-code path on the bad mesh fixture."""
from pathlib import Path

import pytest

from gemtrace.geom import GeomError, load_mesh, validate_mesh


ROOT = Path(__file__).resolve().parent.parent


def test_bad_mesh_reports_all_three_face_classes():
    mesh = load_mesh(ROOT / "tests" / "bad_mesh.json")
    issues = validate_mesh(mesh)
    by_id = {i["facet_id"]: i["kind"] for i in issues}
    assert by_id["BADD01_DEGEN"] == "DEGENERATE_AREA"
    assert by_id["BADD02_FLIP"] == "NORMAL_FLIPPED"
    assert by_id["BADD03_OOR"] == "INDEX_OUT_OF_RANGE"
    try:
        from gemtrace.geom import validate_or_raise
        validate_or_raise(mesh)
        raise AssertionError("expected GeomError")
    except GeomError as exc:
        assert exc.code == "E_GEOM"
        assert len(exc.issues) == 3


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
