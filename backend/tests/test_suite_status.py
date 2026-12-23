import json
import os
import time

from evals.suite_status import summarize


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_summarize_reports_running_ok_errors_complete_and_stale(tmp_path):
    path = tmp_path / "run.jsonl"
    now = time.time()
    write_rows(path, [
        {"event": "settings", "model": "m"},
        {"event": "case", "id": "a", "error": None},
    ])
    info = summarize(path, expected=2, stall_seconds=60, now=now)
    assert info["state"] == "RUNNING_OK"
    assert info["cases"] == 1 and info["errors"] == 0
    write_rows(path, [
        {"event": "settings", "model": "m"},
        {"event": "case", "id": "a", "error": "ClientError"},
    ])
    assert summarize(path, expected=2, stall_seconds=60, now=now)["state"] == "RUNNING_WITH_ERRORS"
    os.utime(path, (now - 120, now - 120))
    assert summarize(path, expected=2, stall_seconds=60, now=now)["state"] == "STALLED"
    write_rows(path, [
        {"event": "settings", "model": "m"},
        {"event": "case", "id": "a"},
        {"event": "excluded", "id": "b"},
        {"event": "complete", "seen": 2},
    ])
    info = summarize(path, expected=2, stall_seconds=60, now=now)
    assert info["state"] == "COMPLETE"
    assert info["complete_event"] is True
    assert summarize(tmp_path / "absent.jsonl", expected=2, stall_seconds=60, now=now)["kind"] == "missing"


def test_summarize_counts_metric_failures_but_ignores_intentional_na(tmp_path):
    path = tmp_path / "ragas.jsonl"
    now = time.time()
    write_rows(path, [
        {"event": "case", "id": "a", "scores": {"faithfulness": 1.0}, "errors": {}},
        {"event": "case", "id": "b", "scores": {"faithfulness": None}, "errors": {"faithfulness": "not_applicable_abstention_or_conflict"}},
        {"event": "case", "id": "c", "scores": {"faithfulness": None}, "errors": {"faithfulness": "InstructorRetryException"}},
    ])
    info = summarize(path, expected=4, stall_seconds=60, now=now)
    assert info["metric_failures"] == 1
    assert info["recent_errors"] == 1
    assert info["state"] == "RUNNING_WITH_ERRORS"
