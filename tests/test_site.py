"""The live page: what it opens with is what the code answers, and nothing on it says more than it should."""
import base64
import hashlib
import json
import re

import pytest

from quarry import sitebuild, web

PAGE = (sitebuild.ROOT / "site" / "index.html").read_text()
WEB = {p.name: p.read_text() for p in sitebuild.WEB.iterdir() if p.suffix in (".js", ".html", ".css")}


@pytest.fixture(scope="module")
def data():
    return sitebuild.payload()


def test_saved_answers_are_the_engines_own(data):
    """The page shows saved answers first. Each must be what the engine would say to the same request."""
    cache = data["book"]["cache"]
    assert len(cache) > 50
    for key in list(cache)[::7]:
        op, args = json.loads(key)
        fresh = web.call(op, args)
        fresh.pop("work", None)
        assert sitebuild.cache_key(op, args) == key
        assert json.loads(json.dumps(fresh)) == json.loads(json.dumps(cache[key])), key[:120]


def test_no_saved_answer_reaches_past_its_role(data):
    for key, out in data["book"]["cache"].items():
        op, args = json.loads(key)
        role = args["ctx"]["role"]
        touched = set(out.get("touched") or [])
        if role != "finance":
            assert "products.unit_cost" not in touched, key[:120]
        if role == "south" and out.get("kind") == "answer":
            assert out["scope"] == "South", key[:120]
    assert data["policy"]["scope"] == {"south": "South"}


def test_only_the_pages_own_scripts_may_run():
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', PAGE).group(1)
    scripts = re.findall(r"<script>(.*?)</script>", PAGE, re.S)
    assert scripts and "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0] and "'unsafe-eval'" not in policy
    for s in scripts:
        assert "sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() in policy
    assert not re.search(r"<[a-z][^>]* on(click|error|load)=", WEB["index.html"] + WEB["app.js"] + WEB["sheets.js"])


def test_sample_text_carries_no_model_name():
    assert not re.search(r"claude|opus|sonnet|haiku|gpt", "".join(WEB.values()), re.I)
    assert "Sample draft" in WEB["app.js"] and "Sample text" in WEB["sheets.js"]
    assert not re.search(r"\brecorded (answer|sql|question)", PAGE, re.I)


def test_old_links_still_lead_somewhere():
    old = re.search(r"OLD = \{(.*?)\}", WEB["app.js"], re.S).group(1)
    for name in ("pins", "review", "guard", "evals", "governance"):
        assert re.search(rf"\b{name}:", old), name
