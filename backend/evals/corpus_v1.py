"""Validate the fictional, organization-separated benchmark corpus."""
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

from app.services.chunking import chunk_pages
from app.services.parsing import parse_document


ROOT = Path(__file__).with_name("corpus-v1")
SPLITS = {"copperline_freight": "development", "nimbus_harbor": "development", "verdant_peak_solar": "development"}
PREFIXES = {"CF": "copperline_freight", "NH": "nimbus_harbor", "VP": "verdant_peak_solar"}


def resolve_case(case, as_of: date):
    if case.get("id") != "NH-Q57":
        return case
    if as_of < date(2026, 10, 1):
        raise ValueError("NH-Q57 has no applicable pricing source before 2026-10-01")
    resolved = dict(case)
    resolved["question"] = f'{case["question"]} Assume a new subscription as of {as_of.isoformat()}.'
    price = "$1,428" if as_of < date(2027, 2, 1) else "$1,632"
    resolved["reference"] = f'{price} before tax, assuming the published 15% annual discount; annual-plan refund requests must be made within 30 days of purchase.'
    return resolved


def load_corpus():
    documents = {}
    for path in sorted(ROOT.glob("*.md")):
        organization = PREFIXES.get(path.stem.split("-", 1)[0])
        if organization is None:
            raise ValueError(f"Unknown organization for {path.name}")
        documents[path.stem] = {"organization": organization, "path": path, "text": path.read_text(encoding="utf-8")}
    cases = [json.loads(line) for line in (ROOT / "cases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    seen = set()
    for case in cases:
        case_id, organization = case["id"], case["organization"]
        if case_id in seen or case["split"] != SPLITS.get(organization):
            raise ValueError(f"Invalid ID or organization split: {case_id}")
        seen.add(case_id)
        if case["expected_outcome"] not in {"answer", "conflict", "insufficient", "refuse", "clarify"} or not case["question"].strip() or not case["reference"].strip():
            raise ValueError(f"Missing outcome or reference: {case_id}")
        refs = case["evidence_documents"]
        combined = case.get("workspace_scope") == "combined"
        if any(doc not in documents or (not combined and documents[doc]["organization"] != organization) for doc in refs):
            raise ValueError(f"Invalid or cross-organization evidence: {case_id}")
        if case["category"] == "multi_hop" and len(set(refs)) < 2:
            raise ValueError(f"Multi-hop case needs two documents: {case_id}")
        if case.get("review_status") == "approved" and not (case.get("evidence_quote") or case.get("evidence_quotes")):
            raise ValueError(f"Approved case needs reviewed evidence: {case_id}")
        if case.get("evidence_quote") and not any(case["evidence_quote"] in documents[doc]["text"] for doc in refs):
            raise ValueError(f"Evidence quote not found: {case_id}")
        for evidence in case.get("evidence_quotes", []):
            if evidence["document"] not in refs or not evidence["quote"] or evidence["quote"] not in documents[evidence["document"]]["text"]:
                raise ValueError(f"Evidence quote not found: {case_id}")
    return documents, cases


def summary(chunk_size=1200, overlap=180):
    documents, cases = load_corpus()
    files = sorted([doc["path"] for doc in documents.values()] + [ROOT / "cases.jsonl"])
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    chunk_count = sum(len(chunk_pages(parse_document(doc["path"], "text/markdown"), chunk_size, overlap)) for doc in documents.values())
    return {"corpus_sha256": digest.hexdigest(), "documents": len(documents), "chunks": chunk_count, "cases": len(cases), "splits": dict(Counter(c["split"] for c in cases)), "categories": dict(Counter(c["category"] for c in cases)), "review_status": dict(Counter(c["review_status"] for c in cases)), "chunk_size": chunk_size, "chunk_overlap": overlap}


if __name__ == "__main__":
    print(json.dumps(summary(), indent=2))
