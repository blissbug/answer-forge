from datetime import date

from evals.corpus_v1 import SPLITS, load_corpus, resolve_case, summary


def test_corpus_has_disjoint_organizations_and_valid_evidence():
    documents, cases = load_corpus()
    assert len(documents) == 15
    assert len(cases) >= 90
    assert {case["split"] for case in cases} == {"development"}
    assert set(SPLITS) == {case["organization"] for case in cases}
    assert all(case["split"] == SPLITS[case["organization"]] for case in cases)
    assert all(case["review_status"] in {"pending", "approved"} for case in cases)
    assert {case["expected_outcome"] for case in cases} == {"answer", "conflict", "insufficient", "refuse", "clarify"}
    combined = [case for case in cases if case.get("workspace_scope") == "combined"]
    assert len(combined) == 4
    assert all(documents[case["evidence_documents"][0]]["organization"] != case["organization"] for case in combined)
    assert sum(bool(case.get("excluded_reason")) for case in cases) == 16
    assert len(next(case for case in cases if case["id"] == "CF01")["evidence_quotes"]) == 6
    assert summary()["chunks"] >= len(documents)


def test_date_sensitive_price_changes_on_effective_date():
    _, cases = load_corpus()
    case = next(case for case in cases if case["id"] == "NH-Q57")
    before = resolve_case(case, date(2027, 1, 31))
    after = resolve_case(case, date(2027, 2, 1))
    assert "$1,428" in before["reference"]
    assert "$1,632" in after["reference"]
    assert "2027-02-01" in after["question"]
    assert case["question"] != after["question"]


def test_reviewed_reference_corrections_are_grounded_in_fixture():
    documents, cases = load_corpus()
    cases_by_id = {case["id"]: case for case in cases}
    restore = cases_by_id["NH-Q10"]
    assert "My restore is slow." in documents["NH-05_community_and_tickets"]["text"]
    assert "Restore slow | Restore in smaller batches" in documents["NH-03_policies_and_support"]["text"]
    assert "NH-03_policies_and_support" in restore["evidence_documents"]
    assert "no support response" in restore["reference"]
    assert "not free" in restore["reference"]
    payment = cases_by_id["VP-Q09"]
    assert "account printed on your signed quotation" in documents["VP-02_quotations_and_packages"]["text"]
    assert "VP-02_quotations_and_packages" in payment["evidence_documents"]
    assert "signed quotation" in payment["reference"]
    assert "unverified message" in payment["reference"]
