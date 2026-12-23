from evals.judge_outcomes import prepare_outcomes


def test_selects_non_answer_cases_and_preserves_failures_and_citations():
    refs = [
        {"id": "conflict", "question": "Q", "reference": "Both terms", "expected_outcome": "conflict", "review_status": "pending"},
        {"id": "missing", "question": "Q", "reference": "No date", "expected_outcome": "insufficient"},
        {"id": "answer", "question": "Q", "reference": "Yes", "expected_outcome": "answer"},
    ]
    rows = [
        {"event": "case", "id": "conflict", "question": "Q", "answer": "Both", "citations": [{"quoted_text": "Source"}]},
        {"event": "case", "id": "missing", "question": "Q", "error": "ClientError"},
        {"event": "case", "id": "answer", "question": "Q", "answer": "Yes"},
    ]
    cases, excluded = prepare_outcomes(rows, refs)
    assert [case["id"] for case in cases] == ["conflict"]
    assert cases[0]["citations"] == ["Source"]
    assert cases[0]["review_status"] == "pending"
    assert excluded == [{"id": "missing", "reason": "run_failed"}]
    all_cases, _ = prepare_outcomes(rows, refs, include_answers=True)
    assert [case["id"] for case in all_cases] == ["conflict", "answer"]
