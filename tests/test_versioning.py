import pytest

from arbiter.versioning import Version, VersionError, VersionRange, latest_satisfying


def test_version_parse_and_order():
    assert Version.parse("1.2.3").tuple == (1, 2, 3)
    assert Version.parse("1.10.0") > Version.parse("1.9.9")
    assert Version.parse("2.0.0") >= Version.parse("2.0.0")


@pytest.mark.parametrize("bad", ["1.2", "v1.2.3", "1.2.x", "", "1.-2.3"])
def test_version_parse_errors(bad):
    with pytest.raises(VersionError):
        Version.parse(bad)


def test_version_range_conjunction():
    version_range = VersionRange.parse(">=1.0.0 <2.0.0")
    assert version_range.satisfies(Version.parse("1.5.0"))
    assert not version_range.satisfies(Version.parse("2.0.0"))


def test_version_range_wildcard_and_equality():
    assert VersionRange.parse("*").is_any
    assert VersionRange.parse("1.0.0").satisfies(Version.parse("1.0.0"))
    assert not VersionRange.parse("!=1.0.0").satisfies(Version.parse("1.0.0"))


def test_latest_satisfying():
    versions = [Version.parse(text) for text in ("1.0.0", "1.1.0", "1.2.0", "2.0.0")]
    chosen = latest_satisfying(versions, VersionRange.parse(">=1.1.0 <2.0.0"))
    assert str(chosen) == "1.2.0"
    assert latest_satisfying(versions, VersionRange.parse(">=3.0.0")) is None


def test_range_parse_error():
    with pytest.raises(VersionError):
        VersionRange.parse(">=nope")
