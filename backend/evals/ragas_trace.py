"""Score saved runs with Ragas while recording each judge verdict and reason.

Run from backend: python -m evals.ragas_trace RUN.jsonl REFERENCES.jsonl OUT.jsonl
Makes the same Gemini calls as ragas_evaluate, but keeps the structured judge
responses so each score can be traced to individual verdicts and reasons.
Add --context-only --precision-only to trace retrieval contexts without answers.
"""
import argparse
import json
import math
import os
from importlib.metadata import version
from pathlib import Path

from evals.ragas_evaluate import load_jsonl, prepare_cases
from evals.provider_check import preflight_gemini
from evals.retry import retry_call
from evals.precision_v2 import PRECISION_VERSION, judge_contexts, partial_precision

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")

PRECISION_CALLS = ("ContextPrecisionOutput", "context_precision")
RECALL_CALLS = ("ContextRecallOutput", "context_recall")
FAITHFULNESS_CALLS = ("StatementGeneratorOutput", "NLIStatementOutput")


def make_recorder(inner):
    from ragas.llms.base import InstructorBaseRagasLLM

    class Recorder(InstructorBaseRagasLLM):
        def __init__(self):
            self.calls = []

        @staticmethod
        def _record(response_model, result):
            output = result.model_dump() if hasattr(result, "model_dump") else result
            return {"response_model": response_model.__name__, "output": output}

        def generate(self, prompt, response_model):
            result = inner.generate(prompt, response_model)
            self.calls.append(self._record(response_model, result))
            return result

        async def agenerate(self, prompt, response_model):
            result = await inner.agenerate(prompt, response_model)
            self.calls.append(self._record(response_model, result))
            return result

    return Recorder()


def matching_calls(calls, response_model):
    return [call["output"] for call in calls if call["response_model"] == response_model]


def average_precision(verdicts):
    hits, total = 0, 0.0
    for index, verdict in enumerate(verdicts, 1):
        if verdict:
            hits += 1
            total += hits / index
    return total / hits if hits else 0.0


def build_trace(name, case, calls):
    if name.startswith("context_precision"):
        outputs = matching_calls(calls, PRECISION_CALLS[0])
        contexts = case["retrieved_contexts"]
        outputs = outputs[-len(contexts):] if len(outputs) >= len(contexts) else outputs
        verdicts = [item.get("verdict") for item in outputs]
        passages = [
            {"index": index, "preview": (contexts[index - 1] if index <= len(contexts) else "")[:160].replace("\n", " "),
             "verdict": verdicts[index - 1], "reason": outputs[index - 1].get("reason")}
            for index in range(1, len(verdicts) + 1)
        ]
        complete = len(outputs) == len(contexts) and all(v in (0, 1) for v in verdicts)
        return {"verdicts": verdicts, "recomputed": average_precision(verdicts) if complete else None, "passages": passages}
    if name == "context_recall":
        outputs = matching_calls(calls, RECALL_CALLS[0])
        latest = outputs[-1] if outputs else {}
        return {"classifications": latest.get("classifications", [])}
    if name == "faithfulness":
        statements = matching_calls(calls, FAITHFULNESS_CALLS[0])
        nli = matching_calls(calls, FAITHFULNESS_CALLS[1])
        return {"statements": statements[-1].get("statements", []) if statements else [],
                "nli": nli[-1].get("statements", []) if nli else []}
    return {}


def trace_case(case, metrics, recorder, view="raw"):
    scores, errors, trace = {}, {}, {}
    for name, metric in metrics.items():
        if name == "faithfulness" and case.get("response_evidence_status") in {"MISSING", "CONFLICTING"}:
            scores[name] = None
            errors[name] = "not_applicable_abstention_or_conflict"
            continue
        field = "response" if name == "faithfulness" else "reference"
        args = {"user_input": case["user_input"], "retrieved_contexts": judge_contexts(case, view), field: case[field]}
        recorder.calls = []
        try:
            def attempt():
                recorder.calls = []
                return metric.score(**args)
            value = float(retry_call(attempt, label=f"{name} {case['id']}").value)
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError("Invalid metric value")
            scores[name] = value
        except Exception as error:
            scores[name] = None
            errors[name] = type(error).__name__
        trace[name] = build_trace(name, case, recorder.calls)
    return {"event": "case", "id": case["id"], "question": case["user_input"], "reference": case["reference"],
            "context_view": view,
            "response_evidence_status": case.get("response_evidence_status"), "scores": scores, "errors": errors, "trace": trace}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("references", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--case-ids", default="", help="Comma-separated case IDs to score")
    parser.add_argument("--judge-model", help="Gemini judge model; defaults to the configured LLM_MODEL")
    parser.add_argument("--precision-prompt", choices=("default", "partial"), default="default")
    parser.add_argument("--context-view", choices=("raw", "authority"), default="raw")
    parser.add_argument("--precision-only", action="store_true")
    parser.add_argument("--context-only", action="store_true", help="Score contexts only; rows need no answer or evidence status")
    args = parser.parse_args()
    if args.output.resolve() in {args.run.resolve(), args.references.resolve()}:
        parser.error("Output must differ from inputs")
    cases, excluded = prepare_cases(load_jsonl(args.run), load_jsonl(args.references), context_only=args.context_only)
    wanted = {item.strip() for item in args.case_ids.split(",") if item.strip()}
    if wanted:
        known = {case["id"] for case in cases}
        unknown = sorted(wanted - known)
        if unknown:
            parser.error(f"Unknown or excluded case IDs: {', '.join(unknown)}")
        cases = [case for case in cases if case["id"] in wanted]
    from google import genai
    from google.genai import types
    from ragas.llms import llm_factory
    from ragas.metrics.collections import ContextPrecision, ContextRecall, Faithfulness
    from app.config import get_settings

    settings = get_settings()
    if not settings.generation_api_key:
        parser.error("Configure LLM_API_KEY, GEMINI_API_KEY, or EMBEDDING_API_KEY")
    if args.judge_model:
        settings = settings.model_copy(update={"llm_model": args.judge_model})
    preflight_gemini(settings)
    model = args.judge_model or settings.llm_model
    inner = llm_factory(model, provider="google", client=genai.Client(api_key=settings.generation_api_key, http_options=types.HttpOptions(timeout=45000)))
    recorder = make_recorder(inner)
    precision_name = "context_precision" if args.precision_prompt == "default" else f"context_precision_{PRECISION_VERSION}"
    precision = ContextPrecision(llm=recorder) if args.precision_prompt == "default" else partial_precision(recorder)
    metrics = {precision_name: precision}
    if args.context_only:
        metrics["context_recall"] = ContextRecall(llm=recorder)
    elif not args.precision_only:
        metrics = {"faithfulness": Faithfulness(llm=recorder), **metrics, "context_recall": ContextRecall(llm=recorder)}
    with args.output.open("x", encoding="utf-8") as output:
        def write(row):
            output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()
        write({"event": "settings", "ragas_version": version("ragas"), "judge_model": model, "precision_prompt": args.precision_prompt, "precision_version": PRECISION_VERSION if args.precision_prompt == "partial" else "ragas-default", "context_view": args.context_view, "context_only": args.context_only, "eligible_cases": len(cases), "excluded_cases": excluded})
        for case in cases:
            row = trace_case(case, metrics, recorder, args.context_view)
            write(row)


if __name__ == "__main__":
    main()
