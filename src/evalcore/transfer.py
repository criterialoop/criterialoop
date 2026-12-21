"""Translate a registered budget option into a separate, reviewable research revision."""

import json
import shutil
import tempfile
from pathlib import Path
from typing import Annotated

from pydantic import Field

from evalcore import budget, costs, reliability, spending
from evalcore.approval import digest, plan_for, read, require
from evalcore.casebank import MIXED, source_key
from evalcore.config import sha256_file
from evalcore.evidence import regular_tree
from evalcore.research import Name, Plan, Strict
from evalcore.runner import collect_study_hashes
from evalcore.scheduler.provider import atomic_write_json
from evalcore.verifier import TASKS, source

Note = Annotated[str, Field(max_length=2000)]
LABELS = {
    "questions": "Bağımsız vaka sayısı ve tekrarlar",
    "profiles": "Profil kapsamı",
    "effect": "Pratik fark",
    "quality": "Kalite toleransları",
}


class Reasons(Strict):
    questions: Note = ""
    profiles: Note = ""
    effect: Note = ""
    quality: Note = ""


class Selection(Strict):
    signature: str
    limits: budget.Limits
    models: int
    repeats: int
    questions: int


class Draft(Strict):
    selection: Selection
    revision: int = Field(ge=1)
    profiles: list[int]
    extra: list[Name] = Field(default_factory=list)
    families: dict[Name, Note] = Field(default_factory=dict)
    minimum_seconds: float | None = Field(default=None, gt=0)
    max_success_loss_pp: float | None = Field(default=None, ge=0, lt=100)
    max_regression_increase_pp: float | None = Field(default=None, ge=0, lt=100)
    minimum_gain_pp: float = Field(ge=0, lt=100)
    reasons: Reasons = Reasons()


def draft_path(app, key):
    # The key is an existing server-issued study identifier.
    file = app.workspace / ".designs" / (key + ".json")
    require(file.resolve() == file, "Geçersiz taslak yolu.")
    return file


def signature(root, report):
    inputs = collect_study_hashes(root)
    # Monetary edits can be previewed on an existing design. The write token
    # below binds the current prices and projected amounts before creation.
    for name in ("specs/pricing.yaml", "specs/spending.json"):
        inputs.pop(name, None)
    return digest([inputs, report])


def offer(app, root, key, report):
    file = draft_path(app, key)
    return report | {"signature": signature(root, report), "has_draft": file.is_file()}


def new_draft(app, plan, selection):
    versions = app.versions(plan.name)
    return Draft(
        selection=selection,
        revision=max(versions + [plan.revision]) + 1,
        profiles=list(range(len(plan.profiles))) if selection.models == len(plan.profiles) else [],
        minimum_gain_pp=plan.minimum_gain_pp,
        minimum_seconds=plan.design.minimum_seconds,
        max_success_loss_pp=plan.design.max_success_loss_pp,
        max_regression_increase_pp=plan.design.max_regression_increase_pp,
    )


def verify_option(root, plan, choice):
    report = budget.calculate({"limits": choice.limits.model_dump()}, plan=plan, root=root)
    require(
        signature(root, report) == choice.signature,
        "Plan, fiyatlar veya pilot değişti. Bütçeyi yeniden hesapla.",
    )
    require(report["chosen"] and not report["issues"], "Aktarılabilir öneri yok.")
    for group in report["alternatives"]:
        if group["models"] == choice.models:
            for row in group["options"]:
                if (
                    row["eligible"]
                    and row["repeats"] == choice.repeats
                    and row["questions"] == choice.questions
                ):
                    return report, row
    raise ValueError("Bu dağılım uygun seçenekler arasında yok.")


def task_hashes(folder):
    return {str(f.relative_to(folder)): sha256_file(f) for f in regular_tree(folder)}


def options(app, p, draft, errors):
    """Keep the exact old tasks. Only add candidates with a compatible workflow."""
    if p.package == "builtin" and any(t not in TASKS for t in draft.extra):
        p.package = MIXED
    available = app.available()
    pool = available.get(MIXED if p.package in ("builtin", MIXED) else p.package, {})
    if p.package == "builtin" and not pool:
        pool = available["builtin"]
    require(set(p.task_ids) <= pool.keys(), "Kaynak paket veya doğrulanmış vaka sürümü bulunamadı.")
    old = set(p.task_ids)
    require(
        len(set(draft.extra)) == len(draft.extra) and not old.intersection(draft.extra),
        "Aynı soru iki kez seçilemez.",
    )
    require(
        draft.families.keys() <= set(draft.extra)
        and (not draft.families or p.package in app.packages),
        "Yalnız ek özel paket sorularının ailesi düzenlenebilir.",
    )
    choices = {}
    sources = set()
    families = set()
    stamps = {}
    for tid in [*p.task_ids, *draft.extra]:
        require(tid in pool, "Soru bu pakette bulunamadı. Doğrulama durumunu incele.")
        item = pool[tid]
        urls = set()
        if item.get("managed"):
            require(item["sdd"] == p.sdd, "Yöntemle uyumlu bir vaka seç.")
            record = app.bank.get(tid)
            stamps[tid] = record["digest"]
            urls = {source_key(s["url"]) for s in record["case"]["sources"]}
            p.design.families[tid] = item["family"]
        elif p.package in ("builtin", MIXED):
            urls = {source_key(source(TASKS[tid]["issue"]))}
        elif tid not in old:
            if family := draft.families.get(tid, "").strip():
                p.design.families[tid] = family
            stamps[tid] = digest(task_hashes(app.packages[p.package] / tid))
        family = p.design.families.get(tid, tid).strip().casefold()
        if family in families or urls & sources:
            errors.append(f"{tid} · Aynı aile veya kaynak birden fazla kez seçildi.")
        families.add(family)
        sources.update(urls)
    for tid, item in pool.items():
        if (
            tid in old
            or (item.get("managed") and item["sdd"] != p.sdd)
            or (p.sdd and not item["change"])
        ):
            continue
        conflict = None
        if item.get("managed"):
            urls = {source_key(s["url"]) for s in app.bank.get(tid)["case"]["sources"]}
            if tid not in draft.extra and (
                urls & sources or item["family"].strip().casefold() in families
            ):
                conflict = "Aynı kaynak veya vaka ailesi"
        choices[tid] = {
            "title": item.get("title", tid),
            "custom": p.package in app.packages,
            "family": item.get("family", tid),
            "conflict": conflict,
        }
    require(set(draft.extra) <= choices.keys(), "Uyumsuz ek soru seçildi.")
    p.task_ids.extend(draft.extra)
    return choices, stamps


def evaluate(app, root, plan, draft):
    selection = draft.selection
    report, row = verify_option(root, plan, selection)
    errors = []
    warnings = []
    p = plan.model_copy(deep=True)
    p.revision = draft.revision
    p.pilot_repeats = report["pilot_k"]
    p.main_repeats = row["repeats"]
    p.max_runs = report["runs"]
    p.max_judge_calls = report["judge"]
    if p.revision <= plan.revision:
        errors.append("Kaynak sürümden daha büyük bir sürüm numarası seç.")
    if p.revision in app.versions(p.name):
        errors.append("Bu sürüm zaten kayıtlı. Başka bir numara seç.")
    ids = draft.profiles
    require(
        len(ids) == len(set(ids)) and all(0 <= i < len(plan.profiles) for i in ids),
        "Geçersiz profil seçimi.",
    )
    p.profiles = [plan.profiles[i] for i in ids]
    if len(ids) != selection.models:
        errors.append(f"Tam olarak {selection.models} profil seç.")
    choices, stamps = options(app, p, draft, errors)
    gap = selection.questions - len(p.task_ids)
    if gap:
        errors.append(f"{gap} soru daha seç." if gap > 0 else f"{-gap} fazla soruyu çıkar.")
    if p.sdd:
        for name in ("minimum_seconds", "max_success_loss_pp", "max_regression_increase_pp"):
            setattr(p.design, name, getattr(draft, name))
    else:
        p.minimum_gain_pp = draft.minimum_gain_pp
    check = reliability.preview(p)
    if check["missing"]:
        errors.append("Karar sınırlarını tamamla · " + ", ".join(check["missing"]))
    labels = LABELS if p.sdd else {k: v for k, v in LABELS.items() if k != "quality"}
    missing = [v for k, v in labels.items() if not getattr(draft.reasons, k).strip()]
    if missing:
        errors.append("Eksik gerekçeler · " + ", ".join(missing))
    # Check edited margins at the selected allocation, not at a larger hypothetical n.
    quality = None
    gain = None
    if len(ids) == selection.models and not check["missing"]:
        recalculated = budget.optimize(
            p, selection.limits.model_copy(update={"min_models": len(ids)})
        )
        group = recalculated["alternatives"][0]
        selected = next(x for x in group["options"] if x["repeats"] == p.main_repeats)
        if not selected["eligible"]:
            errors.append("Güncel fark eşiği bu dağılımla aşılamıyor.")
        quality = group["quality_floor"]
        gain = selected.get("gain")
        if p.sdd and (quality is None or quality > selection.questions):
            warnings.append(
                "Her soruda kalite aynı kalsa bile iki tolerans birlikte doğrulanamıyor."
                + (f" Bu senaryoda en az {quality} soru gerekir." if quality else "")
            )
    cfg = spending.settings(root, plan)
    estimate = None
    if len(ids) == selection.models:
        cfg = cfg.model_copy(
            update={
                "rates": {m.id: cfg.rates[m.id] for m in p.profiles},
                "usage": [cfg.usage[i] for i in ids],
            }
        )
        samples = costs.pilot_samples(root, plan) if report["calibrated"] else {}
        # Source observations stay attached to their original task count, never to the new rows.
        projected = p.model_copy(
            update={"task_ids": plan.task_ids, "pilot_repeats": plan.pilot_repeats}
        )
        estimate = costs.forecast(
            projected, cfg, samples, questions=selection.questions, pilot_repeats=p.pilot_repeats
        )
        if not estimate["total"]["complete"]:
            warnings.append("Maliyet eksik. Bilinmeyen kalemler sıfır sayılmadı.")
        elif cfg.cap is not None and estimate["with_reserve"] > cfg.cap:
            warnings.append(
                "Yedek dahil tahmin kayıtlı USD sınırını aşıyor. Yeni sürümde sınırı gözden geçir."
            )
    if not errors:
        p = Plan.model_validate(p.model_dump())
        require(
            check["independent"] == selection.questions
            and all(
                p.costs[k] == row[k]
                for k in ("pilot", "main", "runs", "judge_calls", "agent_steps")
            ),
            "Plan ile seçilen dağılım uyuşmuyor.",
        )
    monetary = {
        name: sha256_file(root / "specs" / name)
        for name in ("pricing.yaml", "spending.json")
        if (root / "specs" / name).is_file()
    }
    summary = {
        "draft": draft.model_dump(),
        "choice": row,
        "recommended": report["chosen"] == row,
        "calibrated": report["calibrated"],
        "pilot_id": report["pilot_id"],
        "minimum": report["minimum"],
        "pilot_repeats": p.pilot_repeats,
        "max_runs": p.max_runs,
        "max_judge_calls": p.max_judge_calls,
        "choices": choices,
        "package": p.package,
        "independent": check["independent"],
        "quality_floor": quality,
        "gain": gain,
        "errors": errors,
        "warnings": warnings,
        "estimate": estimate,
        "cap": cfg.cap,
        "labels": labels,
        "prices_saved": (root / "specs/spending.json").is_file(),
        "token": digest(
            [draft.model_dump(), stamps, monetary, p.model_dump(), cfg.model_dump(), estimate]
        ),
    }
    return summary, p, cfg


def publish(app, root, plan, p, cfg, result):
    dest = app.destination(p)
    draft = result["draft"]
    receipt = {
        k: result[k] for k in ("draft", "choice", "recommended", "calibrated", "pilot_id", "token")
    }
    receipt.update(
        source_revision=plan.revision,
        source_name=plan.name,
        version=1,
        selected_profiles=[m.model_dump() for m in p.profiles],
        questions=p.task_ids,
        estimate=result["estimate"],
        warnings=result["warnings"],
    )
    with tempfile.TemporaryDirectory(dir=app.workspace) as tmp:
        stage = Path(tmp) / "revision"
        app.materialize(p, stage)
        for tid in plan.task_ids:
            require(
                task_hashes(root / "tasks" / tid) == task_hashes(stage / "tasks" / tid),
                f"{tid} kaynak görevi değişti. Özgün paketi geri yükle.",
            )
        # A custom rubric is part of the source protocol, not a wizard default.
        for f in ("pricing.yaml", "rubric-global.yaml"):
            if (root / "specs" / f).is_file():
                shutil.copyfile(root / "specs" / f, stage / "specs" / f)
        shutil.copyfile(root / "PROTOCOL.md", stage / "specs/source-protocol.md")
        atomic_write_json(
            stage / "specs/allocation.json", json.dumps(receipt, ensure_ascii=False, indent=2)
        )
        limits = draft["selection"]["limits"]
        notes = [
            "",
            "## Bütçeden aktarılan tasarım",
            "",
            f"Kaynak · {plan.name} v{plan.revision}. Yeni sürüm için smoke ve kalibrasyon tekrarlanır.",
            "Seçim · "
            + ("önerilen dağılım" if result["recommended"] else "kullanıcının seçtiği alternatif"),
            f"Üst sınırlar · {limits['runs']} koşu ve {limits['judge']} Jev. Yedek pay %{limits['reserve']}.",
            f"Kullanılabilir sınırlar · {p.max_runs} koşu ve {p.max_judge_calls} Jev.",
            f"{len(p.task_ids)} bağımsız soru hedefi · {p.pilot_repeats} pilot ve {p.main_repeats} ana tekrar.",
            "Profiller · " + ", ".join(f"{m.provider} / {m.id} / {m.effort}" for m in p.profiles),
            "Sorular · " + ", ".join(p.task_ids),
            "",
        ]
        for k, title in result["labels"].items():
            notes.extend([f"### {title}", draft["reasons"][k].strip(), ""])
        if result["estimate"]["total"]["complete"]:
            amount = result["estimate"]["total"]["mean"]
            notes.append(f"Aktarım sırasındaki API eşdeğeri ve Jev tahmini · {amount:.6f} USD.")
        notes.extend(result["warnings"])
        with (stage / "PROTOCOL.md").open("a") as stream:
            stream.write("\n".join(notes) + "\n")
        if result["prices_saved"]:
            spending.install(stage, p, cfg, spending.settings(stage, p).fingerprint(p))
        require(
            plan_for(stage) == p and not dest.exists() and not dest.is_symlink(),
            "Yeni sürüm doğrulanamadı.",
        )
        stage.rename(dest)
    return {"id": app.register(dest)}


def request(app, root, plan, body):
    mode = body["mode"]
    file = draft_path(app, body["id"])
    stored = read(file) if file.is_file() else None
    version = digest(stored) if stored else None
    if mode == "start":
        draft = new_draft(app, plan, Selection.model_validate(body["selection"]))
    elif mode == "resume":
        require(stored, "Kayıtlı tasarım bulunamadı.")
        draft = Draft.model_validate(stored)
    else:
        require(mode in ("preview", "save", "create"), "Geçersiz tasarım işlemi.")
        draft = Draft.model_validate(body["draft"])
    result, p, cfg = evaluate(app, root, plan, draft)
    if mode in ("save", "create"):
        require(body.get("version") == version, "Başka bir sekmede tasarım değişti. Yenile.")
        require(body.get("token") == result["token"], "Önizleme güncel değil. Tekrar incele.")
    if mode == "save":
        file.parent.mkdir(mode=0o700, exist_ok=True)
        ignore = file.parent / ".gitignore"
        if not ignore.exists():
            with ignore.open("x") as stream:
                stream.write("*\n")
        atomic_write_json(file, json.dumps(result["draft"], ensure_ascii=False, indent=2))
        version = digest(result["draft"])
    if mode == "create":
        require(
            body.get("confirm") == "OLUŞTUR" and not result["errors"],
            "Önce tasarım kontrollerini tamamla.",
        )
        return publish(app, root, plan, p, cfg, result)
    return result | {"version": version}
