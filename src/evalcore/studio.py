"""Local, single-user research studio. Only server-registered projects can run."""

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import webbrowser
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml
from pydantic import ValidationError

from evalcore import approval
from evalcore.adapters.registry import list_adapters
from evalcore.anchor_check import functional_allowed, review_anchors
from evalcore.approval import digest, plan_for, read, require
from evalcore.casebank import MIXED, PACKS, CaseBank, leads, seed
from evalcore.config import ASSETS_DIR, sha256_file
from evalcore.design import MIN_MAIN, load_design
from evalcore.design_view import export_page
from evalcore.evidence import load_result
from evalcore.profiles import catalog as profile_catalog
from evalcore.profiles import validate_profiles
from evalcore.project_setup import create
from evalcore.research import Plan, new_draft
from evalcore.runner import collect_study_hashes, load_or_verify_freeze, verified_runs
from evalcore.scheduler.provider import atomic_write_json
from evalcore.terminal import EXTERNAL, inspect_log, latest, render
from evalcore.verifier import CHANGE, CONTRACT, TASKS

REPORTS = (
    "RAPOR.md",
    "REPORT.md",
    "SDD.md",
    "dataset.csv",
    "dataset.json",
    "sdd.json",
    "exclusions.json",
    "reliability.json",
    "GUVENILIRLIK.md",
)
PAID = {"anchors", "first", "run", "retry", "judge"}
STEPS = ("freeze", "first", "run", "grade", "trace", "judge", "report")
ERRORS = (
    ImportError,
    ValueError,
    KeyError,
    OSError,
    TypeError,
    RuntimeError,
    yaml.YAMLError,
    IndexError,
    AttributeError,
    OverflowError,
)


def safe(path):
    require(path.resolve() == path, "Bağlantılı dizin kullanılamaz.")
    return path


def document(path):
    require(safe(path).is_file() and path.stat().st_size <= 20_000_000, "Dosya yok veya çok büyük.")
    return path.read_text(encoding="utf-8")


def save(path, data):
    atomic_write_json(safe(path), json.dumps(data, ensure_ascii=False, allow_nan=False))


def study_plan(root):
    safe(root)
    for part in (
        "specs",
        "tasks",
        "artifacts",
        "reports",
        "experiment.py",
        "specs/plan.yaml",
        "specs/study.yaml",
    ):
        safe(root / part)
    require(not (root / "experiment.py").exists(), "Özel eklentili projeler CLI gerektirir.")
    p = plan_for(root)
    for name in ("REPORT.md", "RAPOR.md", "reports/rapor.html", "reports/report.html"):
        safe(root / name)
    return p


def receipt(root, sid, sdd):
    folder = root / "artifacts" / sid
    required = [name for name in REPORTS if sdd or name not in {"SDD.md", "sdd.json"}]
    if sid != study_plan(root).main:
        required = [
            name for name in required if name not in {"reliability.json", "GUVENILIRLIK.md"}
        ]
    hashes = {name: sha256_file(safe(folder / name)) for name in required}
    cards = []
    for slot, m in verified_runs(root, sid, complete=True):
        cards.append(json.loads(load_result(slot, "scorecard", m)))
    require(cards and cards == read(folder / "dataset.json"), "Rapor ile puan kayıtları uyuşmuyor.")
    return digest(hashes)


def stage_state(folder):
    safe(folder)
    counts = dict.fromkeys(["runs", "grade", "trace", "judge", "errors"], 0)
    counts["statuses"] = {}
    for file in safe(folder / "runs").glob("*/manifest.json"):
        m = read(safe(file))
        counts["runs"] += 1
        counts["statuses"][m["status"]] = counts["statuses"].get(m["status"], 0) + 1
        if m["status"] == "infra_error":
            counts["errors"] += 1
            continue
        for kind in ("grade", "trace", "judge"):
            if (file.parent / (kind + ".json")).is_file():
                counts[kind] += 1
    counts["waiting"] = {}
    for provider in list_adapters():
        pause = safe(folder / f"quota-{provider}.json")
        if pause.is_file():
            until = read(pause)["until"]
            if until > datetime.now(UTC).timestamp():
                counts["waiting"][provider] = until
    counts["frozen"] = (folder / "freeze.lock.json").is_file()
    counts["files"] = [name for name in REPORTS if (folder / name).is_file()]
    return counts


def wizard_draft(data, step):
    """Allow unfinished form values only in the editor, never in a runnable plan."""
    require(type(step) is int and 1 <= step <= 5, "Geçersiz taslak adımı.")
    require(data["version"] == 2, "Eski planı yeni sürüm olarak kaydet.")
    try:
        Plan.model_validate(data)
    except ValidationError as exc:
        # Missing selections, blank controls and inconsistent limits are editable.
        editable = {
            "string_too_short",
            "string_pattern_mismatch",
            "too_short",
            "value_error",
            "greater_than_equal",
            "greater_than",
            "less_than",
            "less_than_equal",
            "string_too_long",
        }
        if any(error["type"] not in editable for error in exc.errors()):
            raise
    require(all(p["provider"] in list_adapters() for p in data["profiles"]), "Sağlayıcı yok.")
    return {**data, "wizard_step": step}


def load_draft(path):
    data = read(safe(path))
    if "wizard_step" in data:
        step = data.pop("wizard_step")
        return wizard_draft(data, step)
    return Plan.model_validate(data).model_dump()


def action_cost(root, plan, phase, action, volume):
    from evalcore.costs import forecast
    from evalcore.spending import settings

    cfg = settings(root, plan)
    if action in {"anchors", "judge"}:
        price = cfg.jev_estimate()
        return {"usd": float(price * volume) if price is not None else None}
    rows = forecast(plan, cfg, {})["rows"]
    active = [r for r in rows if r[phase + "_runs"]]
    prices = [row[phase] for row in active]
    if None in prices:
        return {"usd": None}
    if volume == plan.costs[phase]:
        return {"usd": sum(prices)}
    # Remaining runs may be unevenly distributed across models and arms.
    units = [row[phase] / row[phase + "_runs"] for row in active]
    return {"low": min(units) * volume, "high": max(units) * volume}


def check_freeze(root, plan, body):
    from evalcore.preflight import dashboard

    require(body.get("access_checked") is True, "Model erişimini ve maliyeti doğrula.")
    info = dashboard(root, plan)
    require(not info["issue"], info["issue"])
    for provider, row in info["providers"].items():
        require(
            row["cli"] == "present" and row["volume"] == "registered",
            f"{provider} kurulumu veya oturum alanı eksik. Sağlayıcıları kontrol et.",
        )


def status(root, p):
    """Only propose the next transition. The core revalidates evidence on execution."""
    art = root / "artifacts"
    smoke = art / "smoke.json"
    current = digest(collect_study_hashes(root))
    ready = smoke.exists() and read(smoke).get("ready") is True and read(smoke)["inputs"] == current
    from evalcore.spending import execution_options

    data = {
        "execution": execution_options(root),
        "inputs": current,
        "smoke": ready,
        "review": None,
        "phases": {},
        "approved": False,
    }
    for name, sid in (("pilot", p.pilot), ("main", p.main)):
        data["phases"][name] = stage_state(art / sid)

    def step(phase, action, volume=0):
        data.update(phase=phase, action=action, volume=volume, paid=action in PAID)
        if action in {"smoke", "freeze"}:
            data["agent_cost"] = action_cost(root, p, phase, "run", p.costs[phase])
            if p.judge:
                data["jev_cost"] = action_cost(root, p, phase, "judge", p.costs["judge_calls"])
            data["needs_costs"] = phase == "pilot" and (
                (not data["execution"]["subscription_only"] and data["agent_cost"]["usd"] is None)
                or (p.judge is not None and data["jev_cost"]["usd"] is None)
            )
        if action in PAID:
            from evalcore.spending import balance

            data["balance"] = balance(root, p)
            data["estimate"] = action_cost(root, p, phase, action, volume)
        data["revision_key"] = digest(data)
        return data

    if not ready:
        if any(x["frozen"] for x in data["phases"].values()):
            return step("pilot", "drift")
        return step("pilot", "smoke")
    for phase, sid in (("pilot", p.pilot), ("main", p.main)):
        s = data["phases"][phase]
        total = p.costs[phase]
        folder = art / sid
        if not s["frozen"]:
            return step(phase, "freeze")
        load_or_verify_freeze(root, sid)
        if phase == "pilot":
            check = data["anchor_check"] = review_anchors(root)
            if p.functional_pilot:
                if not functional_allowed(check["state"]):
                    return step(phase, "anchor_review")
                data["quality_waiting"] = check["state"] != "passed"
            else:
                if check["state"] == "pending" and not s["runs"]:
                    return step(phase, "anchors", 8 * len(p.task_ids))
                if check["state"] not in ("passed", "disabled"):
                    return step(phase, "anchor_review")
        require(s["runs"] <= total, "Beklenmeyen koşu sayısı.")
        if s["errors"]:
            return step(phase, "retry", total - s["runs"] + s["errors"])
        if not s["runs"]:
            return step(phase, "first", 1)
        if s["runs"] < total:
            return step(phase, "run", total - s["runs"])
        for key in ("grade", "trace"):
            if s[key] < total:
                return step(phase, key)
        if phase == "pilot" and p.functional_pilot:
            from evalcore.functional import functional_report

            data["functional"] = functional_report(root, sid)
            if check["state"] == "pending" and not s["judge"]:
                return step(phase, "anchors", 8 * len(p.task_ids))
            if check["state"] != "passed":
                return step(phase, "anchor_review")
        if p.judge and s["judge"] < total:
            return step(phase, "judge", 2 * total)
        if p.needs_review and not (folder / "review/human-decisions.json").is_file():
            return step(phase, "human")
        seal = folder / "studio-report.json"
        if not seal.exists():
            return step(phase, "report")
        require(read(seal) == receipt(root, sid, p.sdd), "Rapor dosyaları değişti.")
        if phase == "pilot":
            if not (folder / "calibration.json").exists():
                return step(phase, "check")
            token, tasks, latest, journal, head, _ = approval.history(root, p)
            data["review"] = {
                "token": token,
                "tasks": tasks,
                "latest": latest,
                "head": head,
                "decisions": [
                    read(f)["decision"]
                    for f in sorted(journal.glob("*.json"))
                    if read(f)["decision"]["report"] == token
                ],
            }
            data["approved"] = all(latest.get(t) in approval.ACCEPT for t in tasks)
            if not data["approved"]:
                return step(phase, "review")
    return step("main", "done")


def command(action, sid, *, auto_wait=False):
    if action == "smoke":
        return [["validate", "--strict-tasks"], ["research-smoke"]]
    if action == "anchors":
        return [["calibrate-anchors"]]
    if action == "check":
        return [
            ["check-calibration", "--study", sid, "--verify-references", "--format", "markdown"]
        ]
    if action in {"first", "run", "retry"}:
        flags = {
            "first": ["--limit", "1"],
            "run": ["--resume"],
            "retry": ["--resume", "--retry-infra-errors"],
        }
        return [["run", "--study", sid, *flags[action], *(["--auto-wait"] if auto_wait else [])]]
    require(action in STEPS, "Bu adım otomatik çalıştırılamaz.")
    return [[action, "--study", sid]]


def execute(root, argv):
    require(argv[0] in {"validate", "research-smoke", "freeze", "grade", "trace", "report"},
            "Bu komut yalnızca terminalden çalıştırılır.")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    result = subprocess.run(
        [sys.executable, "-B", "-P", "-m", "evalcore.cli", *argv],
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    if result.returncode:
        # Do not send raw provider output or credentials to the browser.
        hints = {
            "research-smoke": "Docker imajını ve referans çözümleri kontrol et.",
            "validate": "Görev paketini ve planı kontrol et.",
        }
        raise ValueError(
            f"{argv[0]} · çıkış {result.returncode}. "
            + hints.get(argv[0], "Girdileri ve önceki adımı kontrol et.")
        )
    return result.returncode


def perform(root, p, state):
    sid = p.pilot if state["phase"] == "pilot" else p.main
    action = state["action"]
    require(action not in EXTERNAL, "Bu komut yalnızca terminalden çalıştırılır.")
    folder = root / "artifacts" / sid
    for argv in command(action, sid, auto_wait=state.get("execution", {}).get("auto_wait", False)):
        execute(root, argv)
    if action == "report":
        # Keep both language versions when the main report replaces the root summaries.
        for name in ("REPORT.md", "RAPOR.md"):
            atomic_write_json(safe(folder / name), document(root / name))
        save(folder / "studio-report.json", receipt(root, sid, p.sdd))


def catalog(packages):
    result = {
        "builtin": {
            t: {"prompt": d["prompt"] + CONTRACT, "change": CHANGE[t][0]} for t, d in TASKS.items()
        }
    }
    for key, path in packages.items():
        result[key] = {}
        for d in sorted(path.iterdir()):
            if (
                not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", d.name)
                or not (d / "prompt.md").is_file()
            ):
                continue
            result[key][d.name] = {
                "prompt": document(d / "prompt.md"),
                "change": document(d / "change.md") if (d / "change.md").exists() else "",
            }
    return result


class Studio:
    def __init__(self, workspace, studies=(), archives=(), packages=()):
        self.workspace = workspace.resolve()
        self.archives = {}
        for i, (title, path, replay) in enumerate(archives):
            path = Path(path).resolve()
            require(not self.workspace.is_relative_to(path), "Arşiv klasörüne yazılamaz.")
            self.archives[f"a{i}"] = (title, path, Path(replay).resolve() if replay else None)
        self.workspace.mkdir(exist_ok=True, parents=True)
        self.packages = {p.resolve().name: p.resolve() for p in packages}
        require(
            "builtin" not in self.packages and len(self.packages) == len(packages),
            "Farklı paket adları seç.",
        )
        require(not (PACKS.keys() | {MIXED}) & self.packages.keys(), "Vaka paketinin adı ayrılmış.")
        self.bank = CaseBank(self.workspace)
        self.catalog = catalog(self.packages)
        self.roots = {}
        for path in studies:
            self.register(path.resolve())
        for file in sorted(
            self.workspace.glob("*/specs/plan.yaml"), key=lambda f: f.stat().st_mtime_ns
        ):
            self.register(safe(file).parents[1])
        self.guard = threading.Lock()
        self.job = None
        self.restore_token = None

    def register(self, path):
        require(
            all(
                not path.is_relative_to(a) and not a.is_relative_to(path)
                for _, a, _ in self.archives.values()
            ),
            "Arşiv salt okunur.",
        )
        key = digest(str(path))[:16]
        self.roots[key] = path
        return key

    def available(self):
        packages = {**self.catalog, **self.bank.catalog()}
        if "cases-en" in packages:
            packages[MIXED] = {**packages["builtin"], **packages["cases-en"]}
        return packages

    def listings(self):
        items = []
        for key, path in self.roots.items():
            try:
                p = study_plan(path)
                items.append(
                    {
                        "id": key,
                        "title": p.topic,
                        "name": p.name,
                        "version": p.revision,
                        "runs": p.costs["runs"],
                        "questions": len(p.task_ids),
                        "models": len(p.profiles),
                    }
                )
            except ERRORS:
                items.append({"id": key, "title": path.name, "error": True})
        archives = [
            {"id": k, "title": v[0], "rounds": len(read(v[2])) if v[2] else 0}
            for k, v in self.archives.items()
        ]
        drafts = sorted((self.workspace / ".designs").glob("plan-*.json"))
        return {
            "items": items,
            "draft_ids": [f.stem for f in drafts],
            "drafts": [load_draft(f) for f in drafts],
            "archives": archives,
            "job": self.job,
            "minimum_cases": MIN_MAIN,
            "pilot_repeats": 1,
            "templates": {k: new_draft(k).model_dump() for k in ("sdd", "verifier")},
            "catalog": self.available(),
            "providers": list_adapters(),
            "profiles": profile_catalog(),
        }

    def build(self, data):
        p = Plan.model_validate(data)
        dest = self.destination(p)
        self.materialize(p, dest)
        return {"id": self.register(dest)}

    def versions(self, name):
        plans = (
            study_plan(path) for path in self.roots.values() if (path / "specs/plan.yaml").is_file()
        )
        return [p.revision for p in plans if p.name == name]

    def destination(self, p):
        available = self.available()
        require(
            p.package in available and set(p.task_ids) <= available[p.package].keys(),
            "Kayıtlı görev paketi seç.",
        )
        dest = safe(self.workspace / f"{p.name}-v{p.revision}")
        require(
            all(
                not dest.is_relative_to(a) and not a.is_relative_to(dest)
                for _, a, _ in self.archives.values()
            ),
            "Arşiv salt okunur.",
        )
        require(not dest.exists(), "Bu sürüm zaten var. Yeni sürüm numarası seç.")
        require(p.revision not in self.versions(p.name), "Bu ad ve sürüm kayıtlı.")
        return dest

    def materialize(self, p, dest):
        validate_profiles(p)
        if p.package in PACKS or p.package == MIXED:
            self.bank.build(p, dest)
        else:
            create(
                p,
                dest,
                self.packages[p.package].parent if p.package != "builtin" else self.workspace,
            )

    def start(self, key, root, p, state, body):
        action = state["action"]
        require(
            body["action"] == action and body["revision_key"] == state["revision_key"],
            "Durum değişti. Yenile.",
        )
        command(action, p.pilot)
        if action in EXTERNAL:
            require(body.get("op") == "terminal-command","Bu aşamada terminal komutunu alın.")
        else:
            require(body.get("op") == "start","Bu aşamada terminal komutu yok.")
        if action == "freeze":
            require(
                not state["needs_costs"],
                "Maliyet ve kota bölümünde fiyatları ve kullanım tahminlerini doğrula.",
            )
            check_freeze(root, p, body)
        if action in PAID:
            require(
                body.get("confirm") == f"ONAY {state['volume']}", "Ücretli işlem onayı gerekli."
            )
        if action in {"first", "run", "retry"} and state["execution"]["subscription_only"]:
            require(
                body.get("credits_disabled") is True,
                "Abonelik dışı kredi kullanımının kapalı olduğunu doğrula.",
            )
        if action in EXTERNAL:
            tmux=body.get("tmux",False)
            require(type(tmux) is bool,"Geçersiz terminal seçimi.")
            return render(root,p,state,tmux)
        job = {
            "id": key,
            "action": action,
            "phase": state["phase"],
            "running": True,
            "started": datetime.now(UTC).isoformat(),
        }
        return self.launch(job, lambda: perform(root, p, state))

    def launch(self, job, operation):
        self.job = job

        def work():
            try:
                operation()
                finished = {**job, "ok": True}
            except Exception as exc:  # noqa: BLE001 - always release the worker slot
                msg = str(exc) if type(exc) is ValueError else type(exc).__name__
                finished = {**job, "ok": False, "message": msg[:340]}
            with self.guard:
                self.job = {**finished, "running": False}

        threading.Thread(target=work, daemon=False).start()
        return job

    def request(self, body):
        with self.guard:
            op = body["op"]
            if op in {"budget", "allocation"}:
                from evalcore import transfer
                from evalcore.budget import calculate

                if op == "budget" and "id" not in body:
                    return calculate(body)
                require(not (self.job and self.job["running"]), "Devam eden işlemi bekle.")
                root = self.roots[body["id"]]
                plan = study_plan(root)
                pilot = root / "artifacts" / plan.pilot
                require(
                    not (pilot / "freeze.lock.json").exists()
                    or read(root / "artifacts/smoke.json")["inputs"]
                    == digest(collect_study_hashes(root)),
                    "Dondurulmuş plan değişti. Kalibrasyonu incele.",
                )
                if op == "allocation":
                    return transfer.request(self, root, plan, body)
                report = calculate(body, plan=plan, root=root)
                return transfer.offer(self, root, body["id"], report)
            if op == "validation":
                from evalcore.validation import dashboard

                return dashboard()
            if op == "simulation":
                from evalcore.simulation import load_report

                result = load_report(replication=body.get("replication") is True)
                if body.get("download") is True:
                    # Preserve floats in the checksummed JSON across browser serialization.
                    return {"text": json.dumps(result, ensure_ascii=False, indent=2) + "\n"}
                return result
            if op == "list":
                return self.listings()
            if op == "job":
                return self.job or {}
            key = body.get("id")
            if op == "archive":
                title, path, rounds = self.archives[key]
                return {
                    "title": title,
                    "docs": {n: document(path / n) for n in REPORTS[:2] if (path / n).is_file()},
                    "rounds": read(rounds) if rounds else [],
                }
            busy = self.job and self.job["running"]
            if op in {"history", "snapshot", "backup", "preview-restore", "restore"}:
                from evalcore import studio_backup

                if op not in {"history", "snapshot"}:
                    require(not busy, "Devam eden işlemi bekle.")
                try:
                    return studio_backup.request(self, body)
                except studio_backup.BackupError as exc:
                    raise ValueError(str(exc)) from exc
                except (*ERRORS, RecursionError) as exc:
                    # Do not expose paths, Pydantic inputs or untrusted file content.
                    raise ValueError(studio_backup.INVALID) from exc
            if op == "cases":
                return {"items": self.bank.summary(), "job": self.job, "leads": leads()}
            if op == "case-template":
                return seed(body["key"], body["sdd"]).model_dump()
            if op == "case-get":
                row = self.bank.get(key)
                return {**row, "proof": self.bank.proof(row)}
            if op == "case-save":
                require(not busy, "Devam eden işlem var.")
                return self.bank.save(body)
            if op == "case-verify":
                require(not busy, "Devam eden işlem var.")
                row = self.bank.get(key)
                require(row["digest"] == body["digest"], "Vaka sürümü değişti.")
                return self.launch(
                    {
                        "action": "case",
                        "id": key,
                        "running": True,
                        "phase": "case",
                        "started": datetime.now(UTC).isoformat(),
                    },
                    lambda: self.bank.verify(key),
                )
            if op == "save-plan":
                require(not busy, "Devam eden işlem var.")
                if "step" in body:
                    data = wizard_draft(body["plan"], body["step"])
                    path = self.workspace / ".designs" / ("plan-" + digest(data) + ".json")
                    save(path, data)
                    return {"saved": True}
                p = Plan.model_validate(body["plan"])
                require(p.version == 2, "Eski planı yeni sürüm olarak kaydet.")
                data = p.model_dump()
                path = safe(self.workspace / ".designs" / ("plan-" + digest(data) + ".json"))
                save(path, data)
                return {"saved": True, "costs": p.costs}
            if op == "create":
                require(not busy, "Devam eden işlem var.")
                return self.build(body["plan"])
            require(key in self.roots, "Kayıtlı bir çalışma seç.")
            root = self.roots[key]
            p = study_plan(root)
            if op == "review-pack":
                import base64

                from evalcore.review_pack import MODES, archive, files, read_rows

                require(not busy, "Devam eden işlemi bekle.")
                phase, modes = body.get("phase"), body.get("modes")
                require(phase in ("pilot", "main"), "Geçersiz aşama.")
                require(isinstance(modes, list) and 0 < len(modes) <= len(MODES)
                        and all(m in MODES for m in modes), "Hakem türü seçin.")
                sid = p.pilot if phase == "pilot" else p.main
                rows = read_rows(root, sid)
                raw = archive(files(rows, modes))
                return {"zip": base64.b64encode(raw).decode(), "phase": phase, "count": len(rows)}
            if op == "terminal-log":
                return inspect_log(root,p,body["key"])
            if op == "human":
                from evalcore.evaluation import review_cards, review_results

                require(not busy, "İşlem sürüyor.")
                state = status(root, p)
                require(
                    state["action"] == "human" and body["revision_key"] == state["revision_key"],
                    "İnceleme adımı değişti.",
                )
                sid = p.pilot if state["phase"] == "pilot" else p.main
                cards = review_cards(root, sid)
                if "decisions" not in body:
                    return {"cards": cards}
                review_results(cards, body["decisions"])
                path = safe(root / "artifacts" / sid / "review/human-decisions.json")
                path.parent.mkdir(exist_ok=True)
                with path.open("x") as stream:
                    json.dump(body["decisions"], stream, ensure_ascii=False)
                return {"saved": True}
            if op == "providers":
                from evalcore.preflight import dashboard

                require(not busy, "Devam eden işlemi bekle.")
                return dashboard(root, p)
            if op in {"costs", "save_costs"}:
                from evalcore.spending import dashboard

                require(not busy, "Devam eden işlemi bekle.")
                return dashboard(root, p, body)
            if op == "progress":
                return {
                    phase: stage_state(root / "artifacts" / sid)
                    for phase, sid in (("pilot", p.pilot), ("main", p.main))
                }
            if op == "reliability":
                from evalcore.reliability import demo, final_report, preview

                if "example" in body:
                    return demo(body["example"])
                require(not busy, "İşlem sürüyor. Tamamlanınca yeniden aç.")
                state = status(root, p)
                require(state["action"] != "drift", "Dondurulan çalışma değişti. Kanıtları incele.")
                if state["action"] != "done":
                    return preview(p)
                report = final_report(root)
                require(
                    report == read(root / "artifacts" / p.main / "reliability.json"),
                    "Analiz değişti. Kanıtları incele.",
                )
                return report
            if op == "file":
                name = body["name"]
                if name in ("PROTOCOL.md", "SOURCES.md", "README.md", "specs/plan.yaml"):
                    path = root / name
                else:
                    require(name in REPORTS, "Dosya izin listesinde yok.")
                    sid = {"pilot": p.pilot, "main": p.main}[body["phase"]]
                    path = root / "artifacts" / sid / name
                    require(
                        read(path.parent / "studio-report.json") == receipt(root, sid, p.sdd),
                        "Rapor doğrulanamadı.",
                    )
                return {"text": document(path)}
            if op == "design":
                require(not busy, "Önce devam eden işlemi tamamla.")
                p, report = load_design(root)
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "plan.html"
                    export_page(path, p, report, True)
                    return {"html": path.read_text()}
            if op == "detail":
                result = {
                    "plan": p.model_dump(),
                    "costs": p.costs,
                    "job": self.job,
                    "sources": (root / "SOURCES.md").is_file(),
                    "prompts": {
                        t: {
                            file: document(root / "tasks" / t / file)
                            for file in (["prompt.md", "change.md"] if p.sdd else ["prompt.md"])
                        }
                        for t in p.task_ids
                    },
                }
                try:
                    result["state"] = status(root, p)
                    result["external"] = result["state"]["action"] in EXTERNAL
                    result["terminal_key"] = latest(root)
                except ERRORS:
                    result["error"] = (
                        "Plan, kayıt veya kanıt bütünlüğü doğrulanamadı. İşlemler durduruldu."
                    )
                return result
            require(not busy, "Devam eden işlem var.")
            state = status(root, p)
            if op == "review":
                require(
                    state["review"]
                    and not state["phases"]["main"]["frozen"]
                    and state["revision_key"] == body["revision_key"],
                    "Karar için güncel rapor gerekli.",
                )
                return approval.review(
                    root,
                    body["token"],
                    body["task"],
                    body["decision"],
                    body["reviewer"],
                    body["reason"],
                )
            require(op in {"start","terminal-command"}, "Bilinmeyen adım.")
            return self.start(key, root, p, state, body)


def studio_script():
    # A single deferred script avoids losing the entry point when a browser
    # opens a burst of simultaneous HTTP/1.0 connections on loopback.
    modules = (
        "cases",
        "reliability",
        "simulation",
        "validation",
        "budget",
        "transfer",
        "costs",
        "providers",
        "history",
        "panels",
        "studio",
    )
    return "\n;\n".join((ASSETS_DIR / f"{name}.js").read_text() for name in modules)


def server(app, port):
    token = secrets.token_urlsafe(32)
    script = studio_script()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, data, kind="application/json", code=200):
            if kind == "application/json":
                data = json.dumps(data, ensure_ascii=False, allow_nan=False)
            raw = data.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self' 'nonce-"
                + token
                + "'; style-src 'self' 'unsafe-inline'; frame-src blob:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.headers.get("Host") != host:
                return self.send({}, code=404)
            if self.path == "/studio.js":
                return self.send(script, "text/javascript")
            files = {
                "/": ("studio.html", "text/html"),
                "/studio.css": ("studio.css", "text/css"),
            }
            if self.path not in files:
                return self.send({}, code=404)
            name, kind = files[self.path]
            self.send((ASSETS_DIR / name).read_text().replace("STUDIO_TOKEN", token), kind)

        def do_POST(self):
            if (
                self.headers.get("Host") != host
                or self.path != "/api"
                or self.headers.get("Origin") != "http://" + host
                or self.headers.get("X-Studio") != token
                or self.headers.get_content_type() != "application/json"
            ):
                return self.send({}, code=403)
            try:
                n = int(self.headers.get("Content-Length", 0))
                upload = self.headers.get("X-Studio-Backup") == "1"
                require(0 < n <= (68 * 1024 * 1024 if upload else 500000), "Geçersiz istek boyutu.")
                body = json.loads(self.rfile.read(n))
                require(isinstance(body, dict), "İstek geçersiz.")
                if upload:
                    require(
                        body.get("op") in {"preview-restore", "restore"}, "Geçersiz yedek işlemi."
                    )
                result = app.request(body)
                if body["op"] == "design":
                    result["html"] = result["html"].replace(
                        "<script>", f'<script nonce="{token}">', 1
                    )
                self.send(result)
            except ValidationError as exc:
                error = exc.errors()[0]
                self.send(
                    {"error": " · ".join(map(str, error["loc"])) + " " + error["msg"][:200]},
                    code=400,
                )
            except ERRORS as exc:
                msg = (
                    str(exc)[:240]
                    if type(exc) is ValueError
                    else "İşlem engellendi. Planı, dosyaları ve adım sırasını kontrol et."
                )
                self.send({"error": msg}, code=400)

    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    host = f"127.0.0.1:{http.server_port}"
    return http


def run_studio(args):
    try:
        archives = read(args.library.resolve()) if args.library else []
        app = Studio(args.workspace, args.study, archives, args.package)
        with server(app, args.port) as http:
            url = f"http://127.0.0.1:{http.server_port}/"
            print(url, flush=True)
            if args.open:
                webbrowser.open(url)
            http.serve_forever()
    except KeyboardInterrupt:
        return 0
    except ERRORS as exc:
        print(f"Studio · {exc}", file=sys.stderr)
        return 2


def register_studio(sub):
    parser = sub.add_parser("studio", help="Local research workspace")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--study", action="append", type=Path, default=[])
    parser.add_argument("--package", action="append", type=Path, default=[])
    parser.add_argument("--library", type=Path)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true")
    parser.set_defaults(func=run_studio)
