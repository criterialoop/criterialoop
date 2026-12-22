"""Planning-only access to the same Studio engine from the browser worker."""

import json
import re
from pathlib import Path

from pydantic import ValidationError

from evalcore.research import Profile, new_draft
from evalcore.studio import ERRORS, Studio, wizard_draft

OPERATIONS = frozenset({
    "list", "job", "budget", "validation", "simulation", "history", "snapshot",
    "backup", "preview-restore", "restore", "cases", "case-template", "case-get",
    "case-save", "save-plan", "legacy-import",
})
MUTATIONS = frozenset({"case-save", "save-plan", "restore", "legacy-import"})
LOCAL_ONLY = "Bu işlem yerel Studio’da yapılır. Rehberdeki aktarım adımlarını izle."


# Fixed profile IDs used by the already-published first web planner. They are
# retained only when importing its saved records, without altering the catalog.
LEGACY_PROFILES = {
    "claude": ("claude-sonnet-5-5", "medium"),
    "codex": ("gpt-6.1-sol", "medium"),
    "gemini": ("gemini-3.8-flash", "default"),
}


def legacy_draft(row):
    if not re.fullmatch(r"[a-z0-9]{1,40}", row["id"]):
        raise ValueError("Önceki taslak kimliği geçersiz.")
    if row["method"] not in ("sdd", "verifier") or row["pilot_scope"] not in ("standard", "full"):
        raise ValueError("Önceki taslak yöntemi geçersiz.")
    if row["review"] not in ("local", "human", "jev", "both"):
        raise ValueError("Önceki inceleme seçimi geçersiz.")
    base = new_draft(row["method"])
    profiles = [Profile(provider=k, id=LEGACY_PROFILES[k][0], effort=LEGACY_PROFILES[k][1])
                for k in row["models"]]
    plan = base.model_copy(update={
        "name": "study-" + row["id"], "topic": row["topic"],
        "hypothesis": row["hypothesis"], "primary": row["primary"],
        "task_ids": row["task_ids"], "profiles": profiles,
        "pilot_scope": row["pilot_scope"], "main_repeats": row["main_repeats"],
        "judge": "jev-1.14.0" if row["review"] in ("jev", "both") else None,
        "qualitative": row["review"] in ("human", "both"),
    })
    workload = plan.workload(len(plan.task_ids), plan.pilot_repeats, plan.main_repeats)
    data = plan.model_dump()
    data["max_runs"] = max(1, workload["runs"])
    data["max_judge_calls"] = workload["judge_calls"]
    step = min(5, row["step"] + 1)
    wizard_draft(data, step)
    return data, step


class BrowserStudio(Studio):
    def request(self, body):
        if body.get("op") not in OPERATIONS or (
            body["op"] == "budget" and "id" in body
        ):
            raise ValueError(LOCAL_ONLY)
        if body["op"] == "legacy-import":
            rows = body["entries"]
            if not isinstance(rows, list) or len(rows) > 1000:
                raise ValueError("Önceki taslak listesi geçersiz.")
            drafts = [legacy_draft(row) for row in rows]
            for plan, step in drafts:
                super().request({"op": "save-plan", "plan": plan, "step": step})
            return {"imported": len(drafts)}
        return super().request(body)


def dispatch(app: BrowserStudio, payload: str) -> str:
    """Match local API's JSON response, carrying only editable browser operations."""
    try:
        body = json.loads(payload)
        if not isinstance(body, dict):
            raise TypeError("İstek geçersiz.")
        result = app.request(body)
        return json.dumps({"value": result, "changed": body["op"] in MUTATIONS},
                          ensure_ascii=False, allow_nan=False)
    except ValidationError as exc:
        error = exc.errors()[0]
        message = " · ".join(map(str, error["loc"])) + " " + error["msg"][:200]
    except ERRORS as exc:
        message = str(exc)[:240] if type(exc) is ValueError else "İşlem engellendi. Planı ve kayıtları kontrol et."
    return json.dumps({"error": message}, ensure_ascii=False)


def browser_workspace(path: str) -> BrowserStudio:
    return BrowserStudio(Path(path))
