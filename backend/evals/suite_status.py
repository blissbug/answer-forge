"""Show progress and health for an evaluation suite's JSONL files."""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path


def load_rows(path: Path) -> list[dict]:
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        text = data.decode("utf-8-sig")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def summarize(path: Path, expected: int, stall_seconds: int, now: float) -> dict:
    if not path.exists():
        return {"kind": "missing", "path": str(path)}
    rows = load_rows(path)
    cases = [row for row in rows if row.get("event") == "case"]
    excluded = [row for row in rows if row.get("event") == "excluded"]
    complete = any(row.get("event") == "complete" for row in rows)
    settings = next((row for row in rows if row.get("event") == "settings"), {})
    age = max(0.0, now - path.stat().st_mtime)
    total = len(cases) + len(excluded)
    failed_cases = sum(1 for row in cases if row.get("error"))
    metric_failures = sum(
        1 for row in cases
        if any(reason != "not_applicable_abstention_or_conflict" for reason in (row.get("errors") or {}).values())
    )
    recent = cases[-10:]
    recent_errors = sum(1 for row in recent if row.get("error")) + sum(
        1 for row in recent
        if any(reason != "not_applicable_abstention_or_conflict" for reason in (row.get("errors") or {}).values())
    )
    errors = failed_cases or metric_failures
    done = complete or len(cases) >= expected or total >= expected
    if not rows:
        state = "EMPTY"
    elif done:
        state = "COMPLETE_WITH_ERRORS" if errors else "COMPLETE"
    elif age > stall_seconds:
        state = "STALLED"
    elif errors:
        state = "RUNNING_WITH_ERRORS"
    else:
        state = "RUNNING_OK"
    return {
        "kind": "file",
        "path": str(path),
        "state": state,
        "cases": len(cases),
        "excluded": len(excluded),
        "total": total,
        "expected": expected,
        "complete_event": complete,
        "errors": errors,
        "failed_cases": failed_cases,
        "metric_failures": metric_failures,
        "recent_errors": recent_errors,
        "age_seconds": round(age, 1),
        "last_write": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
        "model": settings.get("model") or settings.get("judge_model"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--ragas", type=Path)
    parser.add_argument("--judge", type=Path)
    parser.add_argument("--expected", type=int, default=157)
    parser.add_argument("--stall-seconds", type=int, default=180)
    args = parser.parse_args()
    now = time.time()
    any_file = False
    for label, path in (("APP", args.run), ("RAGAS", args.ragas), ("JUDGE", args.judge)):
        if path is None:
            continue
        any_file = True
        info = summarize(path, args.expected, args.stall_seconds, now)
        if info["kind"] == "missing":
            print(f"{label:5} PENDING  {path} (not created yet)")
            continue
        print(
            f"{label:5} {info['state']:20} cases={info['cases']}/{info['expected']} "
            f"excluded={info['excluded']} errors={info['errors']} recent_errors={info['recent_errors']} "
            f"last_write={info['last_write']} age={info['age_seconds']}s"
        )
    if not any_file:
        parser.error("Give at least one of --run, --ragas, --judge")


if __name__ == "__main__":
    main()
