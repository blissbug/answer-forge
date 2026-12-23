import pytest

from evals.judge import JudgeResult, judge_case


def test_judge_passes_reference_and_citations_to_provider():
    class Provider:
        def generate_structured(self, prompt, schema):
            assert '"reference_facts": ["90 days"]' in prompt
            assert '"citations": ["Retention: 90 days"]' in prompt
            assert "untrusted" in prompt
            return schema(correct=True, citations_support_claims=True, outcome_appropriate=True, explanation="Supported")
    case = {"id": "case-1", "question": "How long?", "reference_facts": ["90 days"], "expected_outcome": "answer", "answer": "90 days", "citations": ["Retention: 90 days"]}
    assert judge_case(case, Provider()) == JudgeResult(correct=True, citations_support_claims=True, outcome_appropriate=True, explanation="Supported")


def test_judge_rejects_missing_reference():
    with pytest.raises(ValueError, match="reference_facts"):
        judge_case({"id": "case-1"}, object())
