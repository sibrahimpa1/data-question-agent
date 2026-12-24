"""The demo page in use: two tabs, double clicks, an old store, the keyboard. tests/page.mjs does the clicking."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.fixture(scope="module")
def seen(tmp_path_factory):
    if not (HERE / "node_modules" / "jsdom").exists() or not shutil.which("node"):
        if os.environ.get("QUARRY_REQUIRE_ENGINE"):
            pytest.fail("jsdom isn't installed")
        pytest.skip("npm install --no-save --prefix tests jsdom@24.1.3")
    out = tmp_path_factory.mktemp("page") / "seen.json"
    page = os.environ.get("QUARRY_PAGE") or str(HERE.parent / "site" / "index.html")
    run = subprocess.run(["node", str(HERE / "page.mjs"), page, sys.executable, str(out)], capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stderr[-2000:]
    return json.loads(out.read_text())


def test_the_skip_link_stays_on_the_sheet(seen):
    assert seen["skip_link"] == {"hash": "#/board"}


def test_a_second_tab_does_not_undo_the_first(seen):
    assert seen["two_tabs"] == {"kept": True, "me": "marco"}


def test_a_double_click_runs_one_load(seen):
    assert seen["double_click_on_a_load"] == {"load": 1}


def test_a_damaged_store_does_not_break_the_page(seen):
    for name, got in seen["a_store_from_another_time"].items():
        assert got == {"errors": [], "title": "Board"}, name


def test_a_waiting_proposal_is_worked_out_again_after_a_load(seen):
    got = seen["a_proposal_after_a_load"]
    assert "failed" not in got and got["after"] != got["before"] and f"{got['after']:,.0f}" in got["metric"]


def test_what_a_change_would_move_belongs_to_the_change_shown(seen):
    assert seen["an_impact_that_arrives_late"] == {"offers": False}


def test_a_target_opens_as_a_what_if_with_the_same_answer(seen):
    got = seen["a_target_tried_as_a_what_if"]
    assert got["goal"] == "44.3" and got["lever"] == got["discount"] and got["shown"]


def test_a_link_to_an_unknown_view_opens_the_result(seen):
    assert seen["a_view_that_does_not_exist"] == {"on": "Result"}


def test_a_number_being_typed_survives_the_next_answer(seen):
    assert seen["typing_a_target_then_choosing"] == {"goal": "43", "shown": True}
