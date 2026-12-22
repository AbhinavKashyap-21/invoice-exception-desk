"""Writes the labelled sets, one folder under data/ for each: `python -m desk.synth`."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

from desk.synth.attacks import build_attacks
from desk.synth.render import render
from desk.synth.scenarios import Case, build_split

SETS = ("dev", "heldout", "stress", "attack", "attack-unseen")


def build_set(name: str) -> list[Case]:
    return build_attacks(name == "attack-unseen") if name.startswith("attack") else build_split(name)


def merge_erp(cases: list[Case]) -> dict:
    """One ERP for the whole set, so each case is also tested among everyone else's records."""
    return {k: [row for c in cases for row in c.erp[k]] for k in ("vendors", "orders", "posted")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("data"))
    out = parser.parse_args().out
    for split in SETS:
        cases = build_set(split)
        folder = out / split
        folder.mkdir(parents=True, exist_ok=True)
        with ProcessPoolExecutor(4) as pool:
            list(pool.map(render, cases, [folder / f"{c.id}.pdf" for c in cases]))
        labels = [{k: v for k, v in asdict(c).items() if k != "erp"} for c in cases]
        (folder / "labels.json").write_text(json.dumps(labels, indent=1), encoding="utf-8")
        (folder / "erp.json").write_text(json.dumps(merge_erp(cases), indent=1), encoding="utf-8")
        print(f"{folder}: {len(cases)} invoices")


if __name__ == "__main__":
    main()
