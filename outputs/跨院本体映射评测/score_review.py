"""Score completed review-study.html downloads against frozen field labels."""
from argparse import ArgumentParser
import json
from pathlib import Path
import re
from statistics import median

HERE = Path(__file__).resolve().parent
FOCUS = {"S03": 4, "S04": 5, "S06": 4, "S07": 4, "S16": 4, "S17": 5, "S19": 6, "S20": 5}
SEQUENCES = (
    (("A", "manual"), ("B", "assisted")), (("B", "assisted"), ("A", "manual")),
    (("A", "assisted"), ("B", "manual")), (("B", "manual"), ("A", "assisted")),
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def score_session(session, cases, fields):
    participant, sequence = session["participant"], session["sequence"]
    if (session["protocol"] != "relay-review/1" or not re.fullmatch(r"[A-Za-z0-9_-]{1,24}", participant)
            or type(sequence) is not int or not 1 <= sequence <= len(SEQUENCES)):
        raise ValueError("Invalid protocol, participant or sequence")
    expected = [
        (case["id"], mode) for group, mode in SEQUENCES[sequence - 1]
        for case in cases if case.get("study") == group
    ]
    records = session["records"]
    if [(record["case_id"], record["mode"]) for record in records] != expected:
        raise ValueError(f"{participant}: incomplete session or mismatched sequence")
    gold = {case["id"]: case["columns"][FOCUS[case["id"]]]["gold"]
            for case in cases if case["id"] in FOCUS}
    for row in records:
        elapsed, background = row["elapsed_ms"], row["background_ms"]
        if (row["answer"] not in fields or type(elapsed) is not int or type(background) is not int
                or not 0 <= background <= elapsed):
            raise ValueError(f"{participant}: invalid answer or timing")
    conditions = {}
    for mode in ("manual", "assisted"):
        answers = [row for row in records if row["mode"] == mode]
        conditions[mode] = {
            "correct": sum(row["answer"] == (gold[row["case_id"]] or "unmapped") for row in answers),
            "tasks": len(answers),
            "elapsed_seconds": sum(row["elapsed_ms"] for row in answers) / 1000,
            "visible_seconds": sum(row["elapsed_ms"] - row["background_ms"] for row in answers) / 1000,
            "background_tasks": sum(row["background_ms"] > 0 for row in answers),
        }
    return {"participant": participant, "sequence": sequence, **conditions}


def aggregate(sessions):
    participants = {session["participant"] for session in sessions}
    if len(participants) != len(sessions):
        raise ValueError("Duplicate participant IDs")
    report = {"participants": len(participants), "sessions": sessions}
    for mode in ("manual", "assisted"):
        rows = [session[mode] for session in sessions]
        report[mode] = {
            "median_elapsed_seconds_for_four_questions": median(row["elapsed_seconds"] for row in rows),
            "median_visible_seconds_for_four_questions": median(row["visible_seconds"] for row in rows),
            "answer_accuracy": sum(row["correct"] for row in rows) / sum(row["tasks"] for row in rows),
            "background_tasks": sum(row["background_tasks"] for row in rows),
        }
    report["median_paired_seconds_saved_for_four_questions"] = round(median(
        row["manual"]["visible_seconds"] - row["assisted"]["visible_seconds"] for row in sessions
    ), 3)
    return report


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    fixtures = read_json(HERE / "fixtures.json")
    sessions = [score_session(read_json(path), fixtures["synthetic_cases"], {*fixtures["fields"], "unmapped"})
                for path in args.files]
    print(json.dumps(aggregate(sessions), ensure_ascii=False, indent=2))
