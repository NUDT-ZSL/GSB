"""Pytest wrapper around the built-in correctness self-test.

Run with: ``python3 -m pytest tests/`` or directly ``python3 -m cavity_bench selftest``.
"""

from cavity_bench.selftest import run_selftest


def test_pipeline_selftest_passes() -> None:
    ok, messages = run_selftest()
    if not ok:
        failed = [m for m in messages if m.startswith("[FAIL]")]
        raise AssertionError("self-test failures:\n" + "\n".join(failed))
