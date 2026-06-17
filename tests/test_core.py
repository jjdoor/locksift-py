import json

import pytest

from locksift.core import (
    parse_semver, classify_bump, parse_lock, diff_locks, summarize, render_report,
)


def test_parse_semver_tolerates_prefixes():
    assert parse_semver("1.2.3") == [1, 2, 3]
    assert parse_semver("^2.0.1") == [2, 0, 1]
    assert parse_semver("~0.10.4") == [0, 10, 4]
    assert parse_semver("v3.4.5") == [3, 4, 5]
    assert parse_semver("1.2.3-beta.1") == [1, 2, 3]
    assert parse_semver("not-a-version") is None


def test_classify_bump():
    assert classify_bump("1.0.0", "2.0.0") == "major"
    assert classify_bump("1.2.0", "1.3.0") == "minor"
    assert classify_bump("1.2.3", "1.2.4") == "patch"
    assert classify_bump("2.0.0", "1.9.9") == "downgrade"
    assert classify_bump("1.0.0", "1.0.0") == "none"
    assert classify_bump("1.0.0-a", "1.0.0-b") == "other"
    assert classify_bump("weird", "1.0.0") == "other"


def test_parse_lock_npm_v3():
    lock = json.dumps({
        "lockfileVersion": 3,
        "packages": {
            "": {"name": "app", "version": "1.0.0"},
            "node_modules/left-pad": {"version": "1.3.0"},
            "node_modules/chalk": {"version": "5.3.0"},
            "node_modules/chalk/node_modules/ansi-styles": {"version": "6.2.1"},
            "packages/my-workspace": {"version": "0.0.0"},  # local workspace, ignored
        },
    })
    res = parse_lock(lock)
    assert res["format"] == "npm"
    assert res["packages"] == {"left-pad": "1.3.0", "chalk": "5.3.0", "ansi-styles": "6.2.1"}


def test_parse_lock_npm_v1():
    lock = json.dumps({
        "lockfileVersion": 1,
        "dependencies": {
            "express": {"version": "4.18.2", "dependencies": {"body-parser": {"version": "1.20.1"}}},
            "lodash": {"version": "4.17.21"},
        },
    })
    res = parse_lock(lock)
    assert res["packages"] == {"express": "4.18.2", "body-parser": "1.20.1", "lodash": "4.17.21"}


def test_parse_lock_pipfile():
    lock = json.dumps({
        "_meta": {"hash": {"sha256": "x"}},
        "default": {"requests": {"version": "==2.31.0"}, "urllib3": {"version": "==2.0.7"}},
        "develop": {"pytest": {"version": "==7.4.3"}},
    })
    res = parse_lock(lock)
    assert res["format"] == "pipfile"
    assert res["packages"] == {"requests": "2.31.0", "urllib3": "2.0.7", "pytest": "7.4.3"}


def test_parse_lock_rejects_junk():
    with pytest.raises(ValueError):
        parse_lock("{not json")
    with pytest.raises(ValueError):
        parse_lock('{"hello":"world"}')
    # a JSON array is "not a JSON object" — same message as the Node build
    with pytest.raises(ValueError, match="not a JSON object"):
        parse_lock("[1,2,3]")


def test_diff_locks_splits():
    old_map = {"a": "1.0.0", "b": "2.0.0", "c": "3.0.0"}
    new_map = {"a": "1.0.0", "b": "2.1.0", "d": "0.1.0"}
    diff = diff_locks(old_map, new_map)
    assert diff["added"] == [{"name": "d", "version": "0.1.0"}]
    assert diff["removed"] == [{"name": "c", "version": "3.0.0"}]
    assert diff["changed"] == [{"name": "b", "from": "2.0.0", "to": "2.1.0", "bump": "minor"}]


def test_diff_locks_sorted():
    diff = diff_locks({}, {"zebra": "1.0.0", "apple": "1.0.0", "mango": "1.0.0"})
    assert [a["name"] for a in diff["added"]] == ["apple", "mango", "zebra"]


def test_summarize_counts():
    diff = diff_locks(
        {"a": "1.0.0", "b": "2.0.0", "c": "5.0.0"},
        {"a": "2.0.0", "b": "1.0.0", "c": "5.0.1", "d": "0.1.0"},
    )
    s = summarize(diff)
    assert s["added"] == 1
    assert s["removed"] == 0
    assert s["changed"] == 3
    assert s["majors"] == 1
    assert s["downgrades"] == 1
    assert s["total"] == 4


def test_render_report_no_changes():
    assert render_report(diff_locks({"a": "1.0.0"}, {"a": "1.0.0"})) == "no dependency changes"


def test_render_report_added_only():
    diff = diff_locks({"a": "1.0.0"}, {"a": "1.0.0", "b": "2.0.0", "c": "3.0.0"})
    assert render_report(diff, added_only=True) == "b@2.0.0\nc@3.0.0"


def test_render_report_plain_text():
    diff = diff_locks({"old": "1.0.0", "up": "1.0.0"}, {"up": "2.0.0", "fresh": "0.1.0"})
    out = render_report(diff)
    assert "Added (1)" in out
    assert "+ fresh@0.1.0" in out
    assert "Removed (1)" in out
    assert "- old@1.0.0" in out
    assert "Changed (1)" in out
    assert "up  1.0.0 → 2.0.0 [major]" in out
    assert "+1  -1  ~1" in out
