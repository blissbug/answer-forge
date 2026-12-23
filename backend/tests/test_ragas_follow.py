import json

import pytest

from evals.ragas_follow import complete_rows, resume_ids


def test_reads_only_complete_utf8_lines(tmp_path):
    path = tmp_path / "run.jsonl"
    path.write_bytes((json.dumps({"id": "one"}) + "\n" + '{"id": "incomplete').encode())
    assert complete_rows(path) == [{"id": "one"}]
    path.write_bytes(path.read_bytes() + b'"}\n')
    assert complete_rows(path) == [{"id": "one"}, {"id": "incomplete"}]


def test_resume_requires_matching_run_and_unique_cases():
    identity = {"input_run": "run.jsonl", "judge_model": "model", "expected_cases": 2}
    rows = [{"event": "settings", **identity}, {"event": "case", "id": "a"}]
    assert resume_ids(rows, identity) == {"a"}
    with pytest.raises(ValueError, match="does not match"):
        resume_ids(rows, {**identity, "judge_model": "other"})
    with pytest.raises(ValueError, match="Duplicate"):
        resume_ids(rows + [{"event": "excluded", "id": "a"}], identity)
