from types import SimpleNamespace

import pytest

from evals.ragas_evaluate import prepare_cases
from evals.run_research_benchmark import RecordingRetrieval
from evals.pipeline_trace import TracedRetrieval
from app.services.retrieval import RetrievalService


def test_prompt_teaches_partial_support_and_irrelevance():
    pytest.importorskip("ragas")
    from evals.precision_v2 import PartialSupportPrompt

    prompt = PartialSupportPrompt()
    assert "at least one" in prompt.instruction
    assert [example[1].verdict for example in prompt.examples] == [1, 1, 0]


def test_context_metadata_stays_aligned_across_repeats_and_reset():
    def item(chunk_id, filename):
        return SimpleNamespace(chunk_id=chunk_id, document_id="doc", filename=filename,
                               content=chunk_id, metadata={"authority": "current"})
    a, b = item("a", "a.md"), item("b", "b.md")
    recorder = RecordingRetrieval(SimpleNamespace(search=lambda *_a, **_k: [a, b, a]),
                                  metadata_resolver=lambda _: {"valid_from": "2026-01-01"})
    recorder.search(None)
    assert recorder.contexts == ["a", "b"]
    assert [m["filename"] for m in recorder.context_metadata] == ["a.md", "b.md"]
    assert recorder.context_metadata[0]["valid_from"] == "2026-01-01"
    recorder.reset()
    assert recorder.contexts == recorder.context_metadata == []


def test_missing_or_misaligned_metadata_is_not_invented():
    pytest.importorskip("ragas")
    from evals.precision_v2 import judge_contexts

    case = {"retrieved_contexts": ["one", "two"]}
    assert judge_contexts(case, "raw") == ["one", "two"]
    with pytest.raises(ValueError, match="requires recorded"):
        judge_contexts(case, "authority")
    case["retrieved_context_metadata"] = [{}]
    with pytest.raises(ValueError, match="Misaligned"):
        judge_contexts(case, "authority")
    case["retrieved_context_metadata"] = [{"authority": "current"}, {}]
    annotated = judge_contexts(case, "authority")
    assert "authority=current" in annotated[0]
    assert "authority=unknown" in annotated[1]


def test_prepare_rejects_misaligned_metadata():
    row = {"event": "case", "id": "x", "question": "Q", "answer": "A",
           "evidence_status": "STRONG", "retrieved_contexts": ["one"],
           "retrieved_context_metadata": []}
    ref = {"id": "x", "question": "Q", "reference": "A", "expected_outcome": "answer"}
    with pytest.raises(ValueError, match="Misaligned"):
        prepare_cases([row], [ref])


def test_incomplete_judge_trace_is_not_scored_as_zero():
    pytest.importorskip("ragas")
    from evals.ragas_trace import build_trace

    case = {"retrieved_contexts": ["a", "b"]}
    calls = [{"response_model": "ContextPrecisionOutput", "output": {"verdict": 1, "reason": "yes"}}]
    trace = build_trace("context_precision_partial-support-v1", case, calls)
    assert trace["recomputed"] is None
    assert trace["passages"][0]["reason"] == "yes"


def test_candidate_tracing_preserves_original_fusion(monkeypatch):
    def result(chunk, document, _distance):
        return SimpleNamespace(chunk_id=chunk.id, filename=document.filename)
    monkeypatch.setattr(RetrievalService, "_result", staticmethod(result))
    doc = SimpleNamespace(filename="a.md", document_metadata={"authority": "current"})
    one = SimpleNamespace(id="a", content="one", chunk_index=0, chunk_metadata={})
    two = SimpleNamespace(id="b", content="two", chunk_index=1, chunk_metadata={})
    rows = [(one, doc, 0.2), (two, doc, 0.4)]
    plain = RetrievalService(None)
    events = []
    traced = TracedRetrieval(None, events=events)
    traced._trace_query = "query"
    expected = plain._fuse(rows, [], 1)
    actual = traced._fuse(rows, [], 1)
    assert [x.chunk_id for x in actual] == [x.chunk_id for x in expected]
    assert [x["chunk_id"] for x in events[0]["ranking"]] == ["a", "b"]
