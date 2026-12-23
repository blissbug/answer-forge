from types import SimpleNamespace

from evals.authority_check import check_cases


def row(case_id: str, question: str, answer: str = "answer", title: str | None = None, status: str = "STRONG") -> dict:
    return {
        "event": "case", "id": case_id, "question": question, "answer": answer, "evidence_status": status,
        "citations": [{"document_title": title}] if title else [], "error": None,
    }


def test_checker_flags_superseded_citation_only_without_history_intent() -> None:
    documents = {
        "old.md": SimpleNamespace(authority="superseded", source_class="unknown"),
        "notes.md": SimpleNamespace(authority="unknown", source_class="community"),
    }
    references = {
        "A": {"must_include": "12%", "must_not_include": "8%"},
        "B": {"must_include": "", "must_not_include": ""},
        "C": {"must_include": "", "must_not_include": ""},
    }
    rows = [
        row("A", "What is the surcharge?", "It is 8%.", title="old.md"),
        row("B", "What did the archived tariff say?", "It was 8%.", title="old.md"),
        row("C", "Tell me about support.", "See the forum.", title="notes.md"),
    ]
    report = check_cases(rows, references, documents)
    assert report["cited_superseded_without_history"] == ["A"]
    assert report["cited_community_or_internal"] == ["C"]
    assert report["must_not_include_violations"] == [{"id": "A", "term": "8%"}]
    assert report["must_include"] == {"hit": 0, "total": 1}
    assert report["statuses"] == {"STRONG": 3}


def test_checker_reports_errors_and_missing_evidence() -> None:
    references = {"D": {"must_include": "No", "must_not_include": ""}}
    rows = [row("D", "Can I back up my phone?", "No.", status="MISSING"), {"event": "case", "id": "E", "question": "q", "error": "Timeout"}]
    report = check_cases(rows, references, {})
    assert report["errors"] == ["E"]
    assert report["must_include"] == {"hit": 1, "total": 1}
