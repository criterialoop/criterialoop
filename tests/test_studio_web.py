import json

import pytest

from evalcore.studio import Studio
from evalcore.studio_web import BrowserStudio, dispatch


def test_browser_plans_and_cases_transfer_to_local_studio(tmp_path):
    browser = BrowserStudio(tmp_path / "browser")
    plan = browser.request({"op": "list"})["templates"]["sdd"]
    browser.request({"op": "save-plan", "plan": plan, "step": 3})
    case = browser.request({"op": "case-template", "key": "dates", "sdd": True})
    browser.request({"op": "case-save", "case": case, "parent": 0})
    text = browser.request({"op": "backup"})["text"]
    local = Studio(tmp_path / "local")
    preview = local.request({"op": "preview-restore", "text": text})
    local.request({"op": "restore", "text": text, "token": preview["token"], "confirm": "restore"})
    assert local.listings()["drafts"] == [{**plan, "wizard_step": 3}]
    assert local.bank.summary()[0]["verified"] is False
    assert not local.roots and local.job is None


@pytest.mark.parametrize("body", [
    {"op": "create"}, {"op": "start"}, {"op": "terminal-command"},
    {"op": "case-verify"}, {"op": "providers"}, {"op": "budget", "id": "study"},
])
def test_browser_rejects_local_execution(tmp_path, body):
    browser = BrowserStudio(tmp_path)
    reply = json.loads(dispatch(browser, json.dumps(body)))
    assert "yerel Studio" in reply["error"]
    assert not browser.roots and browser.job is None


def test_legacy_browser_draft_import_is_idempotent(tmp_path):
    browser = BrowserStudio(tmp_path)
    entry = {"id": "abc123", "method": "sdd", "topic": "Önceki taslak", "hypothesis": "Soru",
             "primary": "Başarı", "task_ids": ["dates", "keys"], "models": ["claude", "codex"],
             "pilot_scope": "standard", "main_repeats": 4, "review": "both", "step": 7}
    request = {"op": "legacy-import", "entries": [entry]}
    browser.request(request)
    browser.request(request)
    plan, = browser.listings()["drafts"]
    assert plan["wizard_step"] == 5
    assert plan["max_runs"] == 36 and plan["max_judge_calls"] == 88
    assert plan["qualitative"] and plan["judge"] == "jev-1.14.0"
