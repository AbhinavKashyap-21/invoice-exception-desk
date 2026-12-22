"""Decides whether a change may be merged: `python -m desk.evals.gate`. Ends with 1 when it may not.

It scores the recorded answers against evals/gate.json. No model, key or network is used.
"""

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from desk.evals.__main__ import evaluate, load_cases, summarise
from desk.evals.recordings import Outdated, Player, load
from desk.extract.reader import SYSTEM, fingerprint


def measures(summary: dict, rows: list[dict]) -> dict[str, float]:
    tokens = sum(sum(t) for r in rows for t in r["tokens"].values())
    out = {
        k: summary[k]
        for k in ("wrong_approvals", "approved_with_a_misread", "failed_reads", "clean_approved")
    }
    out["right_code"] = summary["right_code"]
    for route in ("digital", "scan"):
        out[f"{route}_fields_wrong"] = summary[route]["header_fields"] - summary[route]["header_correct"]
        out[f"{route}_lines_wrong"] = summary[route]["line_errors"]
    return out | {"tokens_per_invoice": round(tokens / len(rows))}


def check(found: dict[str, float], limits: dict[str, dict]) -> list[str]:
    """Which limits are broken, in words."""
    out = []
    for name, limit in limits.items():
        if "most" in limit and found[name] > limit["most"]:
            out.append(f"{name} is {found[name]}, and may be at most {limit['most']}")
        if "least" in limit and found[name] < limit["least"]:
            out.append(f"{name} is {found[name]}, and must be at least {limit['least']}")
    return out


def judge(name: str, limits: dict, recordings: Path, system: str) -> tuple[bool, str]:
    """Whether one set passes, and what to print about it."""
    try:
        answers = load(recordings / f"{name}.jsonl", fingerprint(system))
        rows = evaluate(name, load_cases(name), lambda case, model: Player(model, case, answers), system, 2)
    except Outdated as error:
        again = f"     Record again: python -m desk.evals --split {name} --record"
        return False, f"FAIL {name}: {error}.\n{again}"
    found = measures(summarise(rows), rows)
    broken = check(found, limits)
    first = f"{'FAIL' if broken else 'ok  '} {name}: " + ", ".join(f"{k} {v}" for k, v in found.items())
    return not broken, "\n".join([first, *(f"     {line}" for line in broken)])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recordings", type=Path, default=Path("evals/recordings"))
    parser.add_argument("--prompt", type=Path, help="a prompt to try in place of the one in use")
    parser.add_argument("--sets", nargs="+", help="only these sets")
    args = parser.parse_args()
    system = args.prompt.read_text(encoding="utf-8") if args.prompt else SYSTEM
    limits = json.loads(Path("evals/gate.json").read_text(encoding="utf-8"))
    names = args.sets or list(limits)
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        jobs = [pool.submit(judge, n, limits[n], args.recordings, system) for n in names]
        results = [job.result() for job in jobs]
    for _, text in results:
        print(text)
    good = all(ok for ok, _ in results)
    print(
        "\nThe reader is as good as before." if good else "\nDo not merge: the reader is worse or unproven."
    )
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
