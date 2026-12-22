"""Portable Studio data. Restored studies are inert snapshots, never runnable roots."""

import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import Field

from evalcore import spending, studio
from evalcore.approval import DECISIONS, digest, read
from evalcore.casebank import MIXED, PACKS, Case
from evalcore.costs import Scenario
from evalcore.research import Name, Plan, Strict
from evalcore.studio import document, safe
from evalcore.transfer import Draft, draft_path

LIMIT = 32 * 1024 * 1024
INVALID = "Yedek bozuk, eksik veya biçimi desteklenmiyor."
PRIVATE = "Şüpheli gizli bilgi veya yerel dosya yolu bulundu. İçeriği temizleyip tekrar dene."
# Inspect decoded text, including Markdown, source snippets and dictionary keys.
SENSITIVE = re.compile(
    r"""(?ix)
    -----BEGIN[ ](?:[A-Z0-9]+[ ])*PRIVATE[ ]KEY-----
    | \b(?:sk-(?:ant-|proj-)?|gh[pousr]_|github_pat_|xox[baprs]-|AIza|AKIA|ASIA|ya29\.)[\w.-]{8,}
    | \beyJ[\w-]{6,}\.[\w-]+\.[\w-]+
    | \bbearer\s+[\w./+=-]+
    | \bbasic\s+[a-z0-9+/]{12,}={0,2}
    | (?:^|\s)--(?:api-key|password|token|secret)\s+\S+
    | (?:https?|postgres(?:ql)?|mysql|redis)://[^/\s]+:[^/\s]+@
    | (?:api[ _-]?key|pass(?:word|wd)|parola|şifre|secret|token|authorization|cookie|
        session(?:[_-]?id)?|private[_-]?key|credentials?|access[_-]?key)
        ["']?\s*(?:[:=]|\bis\b)\s*["']?\S+
    | file:// | [a-z]:[\\/] (?!/) | \\\\[\w.-]+\\
    | (?<![\w:/])/(?:Users|home|private|var|tmp|root|etc|opt|mnt|Volumes|run|usr|srv|Applications)/
    | (?<![\w:/])/[a-z0-9_.-]+/[a-z0-9_.-]+/
    | (?<!\w)\.env\b
    """
)


class BackupError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise BackupError(message)


def inspect_text(value):
    if isinstance(value, dict):
        for k, v in value.items():
            inspect_text(k)
            inspect_text(v)
    elif isinstance(value, list):
        for v in value:
            inspect_text(v)
    elif isinstance(value, str):
        require(not SENSITIVE.search(value) and "\x00" not in value, PRIVATE)


class Decision(Strict):
    task: Name
    action: str
    reason: str
    reviewer: str
    utc: str


class Assessment(Strict):
    decision: Literal["pass", "fail"]
    note: str


class Phase(Strict):
    runs: int = Field(ge=0)
    errors: int = Field(ge=0)
    reports: dict[Literal["RAPOR.md", "REPORT.md", "SDD.md", "GUVENILIRLIK.md"], str]
    assessments: list[Assessment]


class Snapshot(Strict):
    plan: Plan
    prompts: dict[Name, dict[Literal["prompt.md", "change.md"], str]]
    settings: Scenario | None
    allocation: Draft | None
    phase: Literal["pilot", "main"]
    action: str
    needs_costs: bool
    pilot: Phase
    main: Phase
    decisions: list[Decision]


class CaseRecord(Strict):
    case: Case
    version: int = Field(ge=1)
    created: str


class Contents(Strict):
    studies: list[Snapshot]
    cases: list[CaseRecord]
    drafts: list[dict]


def validate(data):
    contents = Contents.model_validate(data)
    for item in contents.studies:
        p = item.plan
        require(
            item.action
            in {
                *studio.STEPS,
                *studio.PAID,
                "smoke",
                "check",
                "review",
                "done",
                "drift",
                "anchor_review",
                "human",
                "blocked",
            },
            INVALID,
        )
        require(set(item.prompts) == set(p.task_ids), INVALID)
        require(
            all(d.action in DECISIONS and d.task in p.task_ids for d in item.decisions), INVALID
        )
        if item.settings:
            item.settings.check(p)
    keys = set()
    for row in contents.cases:
        key = row.case.slug, row.version
        require(key not in keys, INVALID)
        keys.add(key)
        datetime.fromisoformat(row.created)
    for plan in [item.plan.model_dump() for item in contents.studies] + contents.drafts:
        require(
            not any(c in plan["package"] for c in ("/", "\\"))
            and plan["package"] not in {".", ".."},
            INVALID,
        )
    for draft in contents.drafts:
        if "wizard_step" in draft:
            plan = draft.copy()
            step = plan.pop("wizard_step")
            studio.wizard_draft(plan, step)
            require(
                plan.keys() | {"pilot_scope", "scoring", "functional_pilot"}
                == Plan.model_fields.keys(),
                INVALID,
            )
        else:
            Plan.model_validate(draft)
    result = contents.model_dump()
    inspect_text(result)
    return result


def snapshots(app):
    folder = safe(app.workspace / ".history")
    for file in sorted(folder.glob("*.json")):
        data = read(safe(file))
        require(digest(data) == file.stem, INVALID)
        yield file.stem, Snapshot.model_validate(data).model_dump()


def current(root, plan):
    try:
        state = studio.status(root, plan)
        return {
            "action": state["action"],
            "phase": state["phase"],
            "needs_costs": state.get("needs_costs", False),
        }
    except studio.ERRORS:
        return {"action": "blocked", "phase": "pilot", "needs_costs": False}


def history(app):
    local = {}
    for key, root in app.roots.items():
        try:
            local[key] = current(root, studio.study_plan(root))
        except studio.ERRORS:
            local[key] = {"action": "blocked", "phase": "pilot", "needs_costs": False}
    restored = [
        {
            "id": key,
            "name": row["plan"]["name"],
            "title": row["plan"]["topic"],
            "version": row["plan"]["revision"],
            "action": row["action"],
            "phase": row["phase"],
            "needs_costs": row["needs_costs"],
        }
        for key, row in snapshots(app)
    ]
    return {"local": local, "restored": restored}


def snapshot(app, key, root):
    p = studio.study_plan(root)
    allocation = draft_path(app, key)
    art = safe(root / "artifacts")
    result = {
        "plan": p.model_dump(),
        "settings": spending.settings(root, p).model_dump()
        if spending.paths(root)[0].exists()
        else None,
        "allocation": read(allocation) if allocation.exists() else None,
        "prompts": {
            t: {
                name: document(root / "tasks" / t / name)
                for name in (["prompt.md", "change.md"] if p.sdd else ["prompt.md"])
            }
            for t in p.task_ids
        },
        "decisions": [],
        **current(root, p),
    }
    for phase, sid in (("pilot", p.pilot), ("main", p.main)):
        folder = safe(art / sid)
        counts = studio.stage_state(folder)
        human = safe(folder / "review/human-decisions.json")
        result[phase] = {
            "runs": counts["runs"],
            "errors": counts["errors"],
            "reports": {n: document(folder / n) for n in counts["files"] if n.endswith(".md")},
            "assessments": [
                {"decision": v["decision"], "note": v["note"]} for v in read(human).values()
            ]
            if human.exists()
            else [],
        }
    for path in sorted(safe(art / p.pilot / "reviews").glob("*.json")):
        d = read(safe(path))["decision"]
        result["decisions"].append({k: d[k] for k in Decision.model_fields})
    return result


def collect(app):
    # Externally registered studies, archives and package trees are not workspace data.
    records = dict(snapshots(app))
    for key, root in app.roots.items():
        if root.parent == app.workspace:
            item = snapshot(app, key, root)
            records[digest(item)] = item
    return {
        "studies": list(records.values()),
        "drafts": [
            studio.load_draft(f)
            for f in sorted(safe(app.workspace / ".designs").glob("plan-*.json"))
        ],
        "cases": [{k: row[k] for k in CaseRecord.model_fields} for row in app.bank.rows()],
    }


def package(data):
    manifest = {
        "format": "evalcore-studio",
        "version": 1,
        "counts": {k: len(v) for k, v in data.items()},
        "contents": data,
    }
    return {**manifest, "sha256": digest(manifest)}


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), INVALID)
    return obj


def unpack(text):
    require(isinstance(text, str) and len(text.encode()) <= LIMIT, INVALID)
    bundle = json.loads(text, object_pairs_hook=unique)
    require(isinstance(bundle, dict), INVALID)
    data = validate(bundle["contents"])
    require(type(bundle["version"]) is int and bundle == package(data), INVALID)
    return data


def identity(plan):
    return plan["name"], plan["revision"]


def prepare(app, incoming):
    existing = collect(app)
    pending = {}
    conflicts = 0
    counts = dict.fromkeys(incoming, 0)
    renamed = {}
    # Imported case definitions need new local verification. Never inherit a receipt.
    cases = {(r["case"]["slug"], r["version"]): r["case"] for r in existing["cases"]}
    for row in incoming["cases"]:
        c, version = row["case"], row["version"]
        slug = c["slug"]
        previous = cases.get((slug, version))
        if previous == c:
            continue
        if previous is not None:
            copy = slug[:32] + "-copy-" + digest(c)[:10]
            renamed[f"{slug}_v{version}"] = f"{copy}_v{version}"
            c = {**c, "slug": copy}
            slug = copy
            if cases.get((slug, version)) == c:
                continue
            conflicts += 1
        key = f"{slug}_v{version}"
        dest = app.bank.file(key)
        require(not app.bank.file(key, True).exists() and dest not in pending, INVALID)
        pending[dest] = {**row, "case": c, "digest": digest(c), "id": key}
        counts["cases"] += 1

    for kind, folder in (("studies", ".history"), ("drafts", ".designs")):
        seen = {digest(x) for x in existing[kind]}
        ids = {identity(x.get("plan", x)) for x in existing[kind]}
        for item in incoming[kind]:
            plan = item.get("plan", item)
            if renamed and plan["package"] in {*PACKS, MIXED}:
                plan["task_ids"] = [renamed.get(t, t) for t in plan["task_ids"]]
                for mapping in [plan["design"]["families"], plan["questions"], plan["followups"]]:
                    for old, new in renamed.items():
                        if old in mapping:
                            mapping[new] = mapping.pop(old)
                if kind == "studies":
                    item["prompts"] = {renamed.get(k, k): v for k, v in item["prompts"].items()}
                    for decision in item["decisions"]:
                        decision["task"] = renamed.get(decision["task"], decision["task"])
            code = digest(item)
            if code in seen:
                continue
            seen.add(code)
            if identity(plan) in ids:
                conflicts += 1
            name = ("plan-" if kind == "drafts" else "") + code + ".json"
            pending[safe(app.workspace / folder / name)] = item
            counts[kind] += 1
    if renamed:
        validate(incoming)
    require(not any(path.exists() for path in pending), INVALID)
    return pending, {
        "new": counts,
        "titles": [s["plan"]["topic"] for s in incoming["studies"][:10]],
        "conflicts": conflicts,
        "skipped": sum(map(len, incoming.values())) - len(pending),
        "token": digest([existing, incoming]),
    }


def publish(workspace, pending):
    # Link complete files only. A concurrent writer can never be overwritten.
    with tempfile.TemporaryDirectory(dir=workspace) as temporary:
        staged = []
        for i, (dest, value) in enumerate(pending.items()):
            path = Path(temporary) / str(i)
            path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False))
            path.chmod(0o600)
            staged.append((path, dest))
        added = []
        try:
            for path, dest in staged:
                safe(dest).parent.mkdir(mode=0o700, exist_ok=True)
                if sys.platform == "emscripten":
                    # The browser worker holds the exclusive workspace lock.
                    if dest.exists():
                        raise FileExistsError(dest)
                    os.replace(path, dest)
                else:
                    os.link(path, dest)
                added.append((path, dest))
        except OSError:
            for path, dest in added:
                if sys.platform == "emscripten" or path.samefile(dest):
                    dest.unlink()
            raise


def request(app, body):
    op = body["op"]
    if op == "history":
        return history(app)
    if op == "snapshot":
        for key, item in snapshots(app):
            if key == body["id"]:
                return item
        raise ValueError("Geçmiş kaydı bulunamadı.")
    if op == "backup":
        data = validate(collect(app))
        text = json.dumps(package(data), ensure_ascii=False, allow_nan=False)
        require(len(text.encode()) <= LIMIT, "Yedek 32 MB sınırını aşıyor.")
        return {"text": text}
    if op == "preview-restore":
        app.restore_token = None
    data = unpack(body["text"])
    pending, preview = prepare(app, data)
    if op == "preview-restore":
        app.restore_token = preview["token"]
        return preview
    require(
        app.restore_token == preview["token"] == body.get("token"),
        "Yedek veya yerel kayıtlar değişti. Önizlemeyi yenile.",
    )
    require(
        body.get("confirm") == ("copy" if preview["conflicts"] else "restore"),
        "Geri yükleme onayı eksik.",
    )
    app.restore_token = None
    publish(app.workspace, pending)
    return preview
