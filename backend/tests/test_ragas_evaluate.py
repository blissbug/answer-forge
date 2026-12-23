from types import SimpleNamespace

import pytest

from evals.ragas_evaluate import prepare_cases, score_case
from evals.run_research_benchmark import RecordingRetrieval


def test_records_deduplicated_actual_search_results_and_resets():
    one = SimpleNamespace(chunk_id="a", content="first")
    two = SimpleNamespace(chunk_id="b", content="second")
    class Retrieval:
        def search(self, *_args, **_kwargs):
            return [one, two, one]
    recorder = RecordingRetrieval(Retrieval())
    assert len(recorder.search(None)) == 3
    recorder.search(None)
    assert recorder.contexts == ["first", "second"]
    recorder.reset()
    assert recorder.contexts == []


def test_prepare_excludes_old_results_conflicts_and_mismatched_questions():
    rows = [
        {"event": "case", "id": "good", "question": "Q?", "answer": "A", "evidence_status": "STRONG", "retrieved_contexts": ["source"]},
        {"event": "case", "id": "old", "question": "Q?", "answer": "A"},
        {"event": "case", "id": "conflict", "question": "Q?", "answer": "A", "retrieved_contexts": ["source"]},
        {"event": "case", "id": "mismatch", "question": "Q?", "answer": "A", "retrieved_contexts": ["source"]},
    ]
    refs = [{"id": x, "question": "Q?", "reference": "A", "expected_outcome": "answer"} for x in ("good", "old", "conflict", "mismatch")]
    refs[2]["expected_outcome"] = "conflict"
    refs[3]["question"] = "Different?"
    cases, excluded = prepare_cases(rows, refs)
    assert [case["id"] for case in cases] == ["good"]
    assert {row["reason"] for row in excluded} == {"missing_retrieved_contexts", "outcome_not_scored_by_ragas", "reference_question_mismatch"}
    with pytest.raises(ValueError, match="Duplicate reference"):
        prepare_cases([], [refs[0], refs[0]])


def test_context_only_accepts_contexts_without_answers():
    rows = [{"event": "case", "id": "one", "question": "Q?", "retrieved_contexts": ["source"]}]
    refs = [{"id": "one", "question": "Q?", "reference": "A", "expected_outcome": "answer"}]
    cases, excluded = prepare_cases(rows, refs, context_only=True)
    assert [case["id"] for case in cases] == ["one"]
    assert excluded == []
    assert cases[0]["response"] is None


def test_metric_failure_is_not_a_zero_or_a_pass():
    class Metric:
        def __init__(self, value): self.value = value
        def score(self, **kwargs):
            assert kwargs["retrieved_contexts"] == ["source"]
            if self.value is None: raise RuntimeError("provider error")
            return SimpleNamespace(value=self.value)
    case = {"id": "one", "user_input": "Q", "response": "A", "reference": "A", "retrieved_contexts": ["source"]}
    result = score_case(case, {"faithfulness": Metric(0.5), "context_precision": Metric(None), "context_recall": Metric(float("nan"))})
    assert result["scores"] == {"faithfulness": 0.5, "context_precision": None, "context_recall": None}
    assert result["errors"] == {"context_precision": "RuntimeError", "context_recall": "ValueError"}
    case["response_evidence_status"] = "MISSING"
    result = score_case(case, {"faithfulness": Metric(1.0)})
    assert result["scores"]["faithfulness"] is None
    assert result["errors"]["faithfulness"] == "not_applicable_abstention_or_conflict"
