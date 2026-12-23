"""Model-judge non-answer outcomes from saved fictional application runs."""
import argparse
import json
import time
from datetime import date
from pathlib import Path

from app.config import get_settings
from app.services.llm import GeminiLLMProvider
from evals.judge import judge_case
from evals.corpus_v1 import resolve_case
from evals.provider_check import preflight_gemini
from evals.ragas_evaluate import load_jsonl
from evals.ragas_follow import complete_rows
from evals.retry import retry_call


def prepare_outcomes(rows, references, include_answers=False):
    refs = {row["id"]: row for row in references}
    if len(refs) != len(references):
        raise ValueError("Duplicate reference ID")
    cases, excluded, seen = [], [], set()
    for row in rows:
        if row.get("event") != "case":
            continue
        case_id = row.get("id")
        if not isinstance(case_id, str) or case_id in seen:
            raise ValueError("Missing or duplicate run case ID")
        seen.add(case_id)
        ref = refs.get(case_id)
        if ref and case_id == "NH-Q57" and row.get("as_of_date"):
            ref = resolve_case(ref, date.fromisoformat(row["as_of_date"]))
        if not ref:
            excluded.append({"id": case_id, "reason": "no_reference"})
        elif ref.get("expected_outcome") == "answer" and not include_answers:
            continue
        elif row.get("error"):
            excluded.append({"id": case_id, "reason": "run_failed"})
        elif row.get("question") != ref.get("question"):
            excluded.append({"id": case_id, "reason": "reference_question_mismatch"})
        elif not isinstance(row.get("answer"), str) or not row["answer"].strip():
            excluded.append({"id": case_id, "reason": "missing_answer"})
        else:
            cases.append({"id": case_id, "question": row["question"], "reference_facts": [ref["reference"]], "expected_outcome": ref["expected_outcome"], "answer": row["answer"], "citations": [c["quoted_text"] for c in row.get("citations", []) if isinstance(c, dict) and isinstance(c.get("quoted_text"), str)], "review_status": ref.get("review_status")})
    return cases, excluded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("references", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--include-answers", action="store_true", help="Also judge cases evaluated by Ragas")
    parser.add_argument("--follow", action="store_true", help="Follow a growing run until all expected cases are judged")
    parser.add_argument("--expected-cases", type=int)
    args = parser.parse_args()
    if args.output.resolve() in {args.run.resolve(), args.references.resolve()}:
        parser.error("Output must differ from inputs")
    if args.follow and (not args.include_answers or not args.expected_cases or args.expected_cases < 1):
        parser.error("Following requires --include-answers and a positive --expected-cases")
    references = load_jsonl(args.references)
    settings = get_settings()
    preflight_gemini(settings)
    provider = GeminiLLMProvider(settings.generation_api_key, settings.llm_model)
    from google import genai
    from google.genai import types
    provider.client = genai.Client(api_key=settings.generation_api_key, http_options=types.HttpOptions(timeout=45000))
    with args.output.open("x", encoding="utf-8") as output:
        def write(row):
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()

        write({"event": "settings", "judge_model": settings.llm_model, "expected_cases": args.expected_cases, "note": "Uncalibrated model judgments, not human labels"})
        seen = set()
        last_change = time.monotonic()
        while True:
            rows = complete_rows(args.run) if args.follow else load_jsonl(args.run)
            cases, excluded = prepare_outcomes(rows, references, args.include_answers)
            pending = [("excluded", row) for row in excluded if row["id"] not in seen]
            pending += [("case", row) for row in cases if row["id"] not in seen]
            for kind, case in pending:
                if kind == "excluded":
                    row = {"event": kind, **case}
                else:
                    try:
                        result = retry_call(lambda case=case: judge_case(case, provider), label=f"judge {case['id']}")
                        row = {"event": "case", "id": case["id"], "expected_outcome": case["expected_outcome"], "review_status": case["review_status"], "result": result.model_dump(), "error": None}
                    except Exception as error:
                        row = {"event": "case", "id": case["id"], "expected_outcome": case["expected_outcome"], "review_status": case["review_status"], "result": None, "error": type(error).__name__}
                write(row)
                seen.add(case["id"])
                last_change = time.monotonic()
            if not args.follow or len(seen) >= args.expected_cases:
                write({"event": "complete", "seen": len(seen)})
                break
            if not pending:
                if time.monotonic() - last_change >= 900:
                    raise TimeoutError("Application run stopped producing cases; judgments are incomplete")
                time.sleep(2)


if __name__ == "__main__":
    main()
