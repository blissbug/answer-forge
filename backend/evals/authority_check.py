"""Deterministic authority checks over a corpus run JSONL. No provider calls.

Reports must_include/must_not_include results plus any answer that cites a
superseded document without history intent. Exit code is 0 unless a
superseded-without-history citation or must_not_include violation is found.
"""
import argparse
import json
from collections import Counter
from pathlib import Path

from app.services.authority import AUTHORITY_SUPERSEDED, detect, is_history_query
from evals.corpus_v1 import ROOT, load_corpus


def classify_documents() -> dict[str, dict]:
    return {path.name: detect(path.name, path.read_text(encoding="utf-8")) for path in sorted(ROOT.glob("*.md"))}


def check_cases(rows: list[dict], references: dict[str, dict], documents: dict[str, object]) -> dict:
    cases = [row for row in rows if row.get("event") == "case"]
    statuses: Counter[str] = Counter()
    violations: list[dict] = []
    include_total = include_hits = 0
    cites_superseded: list[str] = []
    cites_community: list[str] = []
    for row in cases:
        reference = references.get(row["id"])
        if reference is None:
            continue
        statuses[str(row.get("evidence_status") or "ERROR")] += 1
        answer = (row.get("answer") or "").lower().replace("\u00a3", "£")
        for term in (item.strip() for item in (reference.get("must_not_include") or "").split(";") if item.strip()):
            if term.lower() in answer:
                violations.append({"id": row["id"], "term": term})
        for term in (item.strip() for item in (reference.get("must_include") or "").split(";") if item.strip()):
            include_total += 1
            if term.lower() in answer:
                include_hits += 1
        titles = [citation.get("document_title") or "" for citation in (row.get("citations") or [])]
        history = is_history_query(row.get("question") or "")
        for title in titles:
            authority = documents.get(title)
            if authority is None:
                continue
            if authority.authority == AUTHORITY_SUPERSEDED and not history:
                cites_superseded.append(row["id"])
                break
            if authority.source_class in {"community", "internal"}:
                cites_community.append(row["id"])
                break
    return {
        "cases": len(cases),
        "statuses": dict(statuses),
        "must_include": {"hit": include_hits, "total": include_total},
        "must_not_include_violations": violations,
        "cited_superseded_without_history": cites_superseded,
        "cited_community_or_internal": cites_community,
        "errors": [row["id"] for row in cases if row.get("error")],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_jsonl")
    args = parser.parse_args()
    rows = [json.loads(line) for line in Path(args.run_jsonl).read_text(encoding="utf-8").splitlines() if line.strip()]
    report = check_cases(rows, {case["id"]: case for case in load_corpus()[1]}, classify_documents())
    print(json.dumps(report, indent=2))
    return 1 if report["errors"] or report["must_not_include_violations"] or report["cited_superseded_without_history"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
