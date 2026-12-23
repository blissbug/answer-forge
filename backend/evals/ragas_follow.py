"""Score a growing fictional evaluation run as JSONL cases become available."""
import argparse
import json
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from app.config import get_settings
from evals.provider_check import preflight_gemini
from evals.ragas_evaluate import load_jsonl, prepare_cases, score_case


def complete_rows(path: Path) -> list[dict]:
    # A writer can still be emitting the final line when the file is read.
    data = path.read_bytes()
    if not data.endswith(b"\n"):
        data = data[:data.rfind(b"\n") + 1]
    return [json.loads(line) for line in data.decode("utf-8-sig").splitlines() if line.strip()]


def resume_ids(rows, identity):
    if not rows or any(rows[0].get(key) != value for key, value in identity.items()):
        raise ValueError("Saved scoring run does not match the source, model or corpus")
    ids = [row["id"] for row in rows if row.get("event") in {"case", "excluded"}]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate completed scoring case")
    return set(ids)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("references", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected-cases", type=int, required=True)
    parser.add_argument("--idle-timeout", type=int, default=900)
    parser.add_argument("--workers", type=int, default=1, choices=(1, 2))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.expected_cases < 1 or args.idle_timeout < 1:
        parser.error("Counts and timeout must be positive")
    if args.output.resolve() in {args.run.resolve(), args.references.resolve()}:
        parser.error("Output must differ from inputs")

    from google import genai
    from google.genai import types
    from ragas.llms import llm_factory
    from ragas.metrics.collections import ContextPrecision, ContextRecall, Faithfulness

    settings = get_settings()
    if not settings.generation_api_key:
        parser.error("Configure a Gemini generation key")
    preflight_gemini(settings)
    def score(case):
        client = genai.Client(api_key=settings.generation_api_key, http_options=types.HttpOptions(timeout=45000))
        try:
            llm = llm_factory(settings.llm_model, provider="google", client=client)
            metrics = {"faithfulness": Faithfulness(llm=llm), "context_precision": ContextPrecision(llm=llm), "context_recall": ContextRecall(llm=llm)}
            return score_case(case, metrics)
        finally:
            client.close()

    references = load_jsonl(args.references)
    run_rows = complete_rows(args.run)
    if not run_rows or run_rows[0].get("event") != "settings":
        parser.error("The application run must have its settings row")
    identity = {"input_run": str(args.run.resolve()), "corpus_sha256": run_rows[0].get("corpus_sha256"), "judge_model": settings.llm_model, "expected_cases": args.expected_cases}
    seen = resume_ids(complete_rows(args.output), identity) if args.resume else set()
    last_change = time.monotonic()
    with args.output.open("a" if args.resume else "x", encoding="utf-8") as output, ThreadPoolExecutor(max_workers=args.workers) as pool:
        def write(row):
            output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()

        if not args.resume:
            write({"event": "settings", **identity, "mode": "follow"})
        futures = {}
        while len(seen) < args.expected_cases:
            cases, excluded = prepare_cases(complete_rows(args.run), references)
            inflight = set(futures.values())
            for row in excluded:
                if row["id"] not in seen:
                    write({"event": "excluded", **row})
                    seen.add(row["id"])
                    last_change = time.monotonic()
            for row in cases:
                if len(futures) >= args.workers:
                    break
                if row["id"] not in seen and row["id"] not in inflight:
                    futures[pool.submit(score, row)] = row["id"]
                    inflight.add(row["id"])
            if futures:
                done, _ = wait(futures, timeout=2, return_when=FIRST_COMPLETED)
                for future in done:
                    case_id = futures.pop(future)
                    try:
                        result = future.result()
                    except Exception as error:
                        result = {"id": case_id, "scores": {}, "errors": {"scoring": type(error).__name__}}
                    write({"event": "case", **result})
                    seen.add(case_id)
                    last_change = time.monotonic()
            else:
                if time.monotonic() - last_change >= args.idle_timeout:
                    raise TimeoutError("Application run stopped producing cases; results are incomplete")
                time.sleep(2)
        write({"event": "complete", "seen": len(seen)})


if __name__ == "__main__":
    main()
