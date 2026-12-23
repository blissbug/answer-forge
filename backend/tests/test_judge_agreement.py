import pytest

from evals.judge_agreement import compare


def test_counts_errors_without_treating_failed_judge_as_pass():
    humans = [{"id": "a", "correct": False}, {"id": "b", "correct": True}, {"id": "c", "correct": True}]
    judges = [{"id": "a", "result": {"correct": True}}, {"id": "b", "result": {"correct": True}}, {"id": "c", "result": None}]
    result = compare(humans, judges)["correct"]
    assert result == {"agree": 1, "false_accept": 1, "false_reject": 0, "unscored": 1, "scored": 2, "agreement": 0.5}


def test_rejects_missing_or_duplicate_ids():
    with pytest.raises(ValueError):
        compare([{"id": "a"}], [])
    with pytest.raises(ValueError):
        compare([{"id": "a"}, {"id": "a"}], [])
