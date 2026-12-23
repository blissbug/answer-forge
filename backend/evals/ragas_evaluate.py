"""Score saved fictional knowledge-chat runs with Ragas; this calls Gemini.

Run from backend: python -m evals.ragas_evaluate RUN.jsonl REFERENCES.jsonl OUT.jsonl
The output path must not already exist. Each call sends inputs to Gemini.
"""
import argparse
import json
import math
import os
from datetime import date
from importlib.metadata import version
from pathlib import Path

from evals.provider_check import preflight_gemini
from evals.retry import retry_call

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")


def load_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig") as source:
        return [json.loads(line) for line in source if line.strip()]


def prepare_cases(rows: list[dict], references: list[dict], context_only: bool = False) -> tuple[list[dict], list[dict]]:
    refs = {}
    for ref in references:
        if ref["id"] in refs:
            raise ValueError("Duplicate reference ID")
        refs[ref["id"]] = ref
    eligible, excluded = [], []
    seen = set()
    for row in rows:
        if row.get("event") != "case":
            continue
        case_id = row.get("id")
        if not isinstance(case_id, str) or case_id in seen:
            raise ValueError("Missing or duplicate run case ID")
        seen.add(case_id)
        ref = refs.get(case_id)
        if ref and case_id == "NH-Q57" and row.get("as_of_date"):
            from evals.corpus_v1 import resolve_case
            ref = resolve_case(ref, date.fromisoformat(row["as_of_date"]))
        reason = None
        if row.get("error"):
            reason = "run_failed"
        elif not ref:
            reason = "no_reference"
        elif ref.get("question") != row.get("question"):
            reason = "reference_question_mismatch"
        elif ref.get("expected_outcome") != "answer":
            reason = "outcome_not_scored_by_ragas"
        elif not isinstance(ref.get("reference"), str) or not ref["reference"].strip():
            reason = "missing_reference_answer"
        elif not context_only and (not isinstance(row.get("answer"), str) or not row["answer"].strip()):
            reason = "missing_answer"
        elif not isinstance(row.get("retrieved_contexts"), list) or not row["retrieved_contexts"] or not all(isinstance(x, str) and x.strip() for x in row["retrieved_contexts"]):
            reason = "missing_retrieved_contexts"
        elif not context_only and row.get("evidence_status") not in {"STRONG", "PARTIAL", "MISSING", "CONFLICTING"}:
            reason = "missing_evidence_status"
        if reason:
            excluded.append({"id": case_id, "reason": reason})
        else:
            metadata = row.get("retrieved_context_metadata")
            if metadata is not None and (not isinstance(metadata, list) or len(metadata) != len(row["retrieved_contexts"]) or not all(isinstance(m, dict) for m in metadata)):
                raise ValueError(f"Misaligned retrieved context metadata for {case_id}")
            eligible.append({"id": case_id, "user_input": row["question"], "response": row.get("answer"), "response_evidence_status": row.get("evidence_status"), "retrieved_contexts": row["retrieved_contexts"], "retrieved_context_metadata": metadata, "reference": ref["reference"]})
    return eligible, excluded


def score_case(case: dict, metrics: dict, context_view: str = "raw") -> dict:
    from evals.precision_v2 import judge_contexts

    scores, errors = {}, {}
    for name, metric in metrics.items():
        if name == "faithfulness" and case.get("response_evidence_status") in {"MISSING", "CONFLICTING"}:
            scores[name] = None
            errors[name] = "not_applicable_abstention_or_conflict"
            continue
        args = {"user_input": case["user_input"], "retrieved_contexts": judge_contexts(case, context_view)}
        args["response" if name == "faithfulness" else "reference"] = case["response" if name == "faithfulness" else "reference"]
        try:
            value = float(retry_call(lambda metric=metric, args=args: metric.score(**args), label=f"{name} {case['id']}").value)
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError("Invalid metric value")
            scores[name] = value
        except Exception as error:
            scores[name] = None
            errors[name] = type(error).__name__
    return {"id": case["id"], "response_evidence_status": case.get("response_evidence_status"), "scores": scores, "errors": errors}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("references", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--judge-model", help="Gemini judge model; defaults to the configured LLM_MODEL")
    parser.add_argument("--max-cases", type=int, default=5, help="Maximum scored cases (default: 5 to limit quota)")
    parser.add_argument("--precision-prompt", choices=("default", "partial"), default="default")
    parser.add_argument("--context-view", choices=("raw", "authority"), default="raw")
    parser.add_argument("--context-only", action="store_true", help="Score only context precision/recall; rows need no answer")
    args = parser.parse_args()
    if args.max_cases < 1:
        parser.error("--max-cases must be positive")
    if args.output.resolve() in {args.run.resolve(), args.references.resolve()}:
        parser.error("Output must differ from inputs")
    cases, excluded = prepare_cases(load_jsonl(args.run), load_jsonl(args.references), context_only=args.context_only)
    from google import genai
    from google.genai import types
    from ragas.llms import llm_factory
    from ragas.metrics.collections import ContextPrecision, ContextRecall, Faithfulness
    from app.config import get_settings
    from evals.precision_v2 import PRECISION_VERSION, partial_precision

    settings = get_settings()
    if not settings.generation_api_key:
        parser.error("Configure LLM_API_KEY, GEMINI_API_KEY, or EMBEDDING_API_KEY")
    if args.judge_model:
        settings = settings.model_copy(update={"llm_model": args.judge_model})
    preflight_gemini(settings)
    model = args.judge_model or settings.llm_model
    llm = llm_factory(model, provider="google", client=genai.Client(api_key=settings.generation_api_key, http_options=types.HttpOptions(timeout=45000)))
    precision_name = "context_precision" if args.precision_prompt == "default" else f"context_precision_{PRECISION_VERSION}"
    precision = ContextPrecision(llm=llm) if args.precision_prompt == "default" else partial_precision(llm)
    metrics = {precision_name: precision, "context_recall": ContextRecall(llm=llm)}
    if not args.context_only:
        metrics["faithfulness"] = Faithfulness(llm=llm)
    with args.output.open("x", encoding="utf-8") as output:
        def write(row):
            output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()
        write({"event": "settings", "ragas_version": version("ragas"), "judge_model": model, "precision_version": PRECISION_VERSION if args.precision_prompt == "partial" else "ragas-default", "context_view": args.context_view, "context_only": args.context_only, "eligible_cases": len(cases), "max_cases": args.max_cases, "excluded_cases": excluded})
        for case in cases[:args.max_cases]:
            write({"event": "case", **score_case(case, metrics, args.context_view)})
        for case in cases[args.max_cases:]:
            write({"event": "excluded", "id": case["id"], "reason": "case_limit"})


if __name__ == "__main__":
    main()
