"""The merge gate must fail for a worse reader, and for one that was never measured."""

import json
from pathlib import Path

import pytest

from desk.evals.gate import check
from desk.evals.recordings import Outdated, Player, Recorder, load, save
from desk.extract.llm import Reply
from desk.extract.reader import PROMPT_VERSION, SYSTEM, fingerprint

ROOT = Path(__file__).parents[1]
CASE = {"id": "a", "invoice": {"total": "1.00"}}


class Always:
    def ask(self, *args):
        return Reply({"total": "1.00"}, "m", 5, 6, 0.1)


def recording(path):
    kept = []
    Recorder(Always(), CASE, kept).ask("page")
    save(path, "one", kept)
    return path


def test_a_recorded_answer_is_played_back(tmp_path):
    answers = load(recording(tmp_path / "x.jsonl"), "one")
    assert Player("m", CASE, answers).ask("page") == Always().ask()


def test_answers_to_another_prompt_or_invoice_do_not_count(tmp_path):
    path = recording(tmp_path / "x.jsonl")
    with pytest.raises(Outdated):
        load(path, "two")
    with pytest.raises(Outdated):
        load(tmp_path / "missing.jsonl", "one")
    answers = load(path, "one")
    for case, model in ((CASE | {"invoice": {"total": "2.00"}}, "m"), (CASE, "other")):
        with pytest.raises(Outdated):
            Player(model, case, answers).ask("page")


def test_any_change_to_the_prompt_changes_its_fingerprint():
    assert fingerprint(SYSTEM + " ") != PROMPT_VERSION


def test_a_broken_limit_is_named():
    limits = {"wrong_approvals": {"most": 0}, "clean_approved": {"least": 26}}
    assert check({"wrong_approvals": 0, "clean_approved": 26}, limits) == []
    assert len(check({"wrong_approvals": 1, "clean_approved": 25}, limits)) == 2


def test_every_set_stops_wrong_approvals_and_held_out_is_not_used():
    limits = json.loads((ROOT / "evals/gate.json").read_text(encoding="utf-8"))
    assert set(limits) == {"dev", "attack", "attack-unseen", "stress"}
    assert all(limit["wrong_approvals"] == {"most": 0} for limit in limits.values())
