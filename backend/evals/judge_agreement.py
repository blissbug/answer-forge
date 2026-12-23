"""Compare independently human-labeled JSONL cases with saved judge results."""
import argparse
import json
from pathlib import Path


FIELDS = ("correct", "citations_support_claims", "outcome_appropriate")


def compare(humans: list[dict], judges: list[dict]) -> dict:
    def index(rows: list[dict]) -> dict:
        ids = [row["id"] for row in rows]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate case IDs")
        return {row["id"]: row for row in rows}
    human_by_id, judge_by_id = index(humans), index(judges)
    if set(human_by_id) != set(judge_by_id):
        raise ValueError("Human and judge case IDs must match")
    summary = {}
    for field in FIELDS:
        counts = {"agree": 0, "false_accept": 0, "false_reject": 0, "unscored": 0}
        for case_id, human in human_by_id.items():
            label = human.get(field)
            result = judge_by_id[case_id].get("result")
            verdict = result.get(field) if isinstance(result, dict) else None
            if not isinstance(label, bool) or not isinstance(verdict, bool):
                counts["unscored"] += 1
            elif label == verdict:
                counts["agree"] += 1
            elif verdict:
                counts["false_accept"] += 1
            else:
                counts["false_reject"] += 1
        counts["scored"] = len(humans) - counts["unscored"]
        counts["agreement"] = counts["agree"] / counts["scored"] if counts["scored"] else None
        summary[field] = counts
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("human_labels", type=Path)
    parser.add_argument("judge_results", type=Path)
    args = parser.parse_args()
    def read(path: Path) -> list[dict]:
        with path.open(encoding="utf-8") as source:
            return [json.loads(line) for line in source if line.strip()]
    print(json.dumps(compare(read(args.human_labels), read(args.judge_results)), indent=2))


if __name__ == "__main__":
    main()
