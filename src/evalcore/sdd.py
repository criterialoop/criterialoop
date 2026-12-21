"""Two independent sessions on one worktree, with a pre-code checkpoint in the SDD arm."""

import json
import shutil
from statistics import mean

from evalcore.config import sha256_file, sha256_text
from evalcore.doc_evidence import document_evidence
from evalcore.evidence import load_result, regular_tree
from evalcore.executors.base import TurnResult, TurnSpec
from evalcore.grading import isolated_grade
from evalcore.sandbox import stage_workspace
from evalcore.schemas import GradeResult

FILES = ("SPEC.md", "PLAN.md", "TASKS.md")
PLANNING = """Before writing code, prepare three project files for this task.
File restrictions on the implementation apply when you write the program.
This planning turn permits only the three documents below.
SPEC.md must describe requirements, behavior at boundaries and acceptance criteria.
PLAN.md must describe the technical approach and implementation order.
TASKS.md must contain an actionable task checklist.
Do not implement or modify other files yet."""


def stage_instructions(task):
    marker = task / "prompt-language.txt"
    if marker.is_file() and marker.read_text().strip() == "tr":
        return (
            """Kod yazmadan önce bu görev için üç proje dosyası hazırla.
Uygulama dosyalarına ilişkin kısıtlar programı yazarken geçerlidir.
Bu planlama turunda yalnızca aşağıdaki üç belgeyi yazabilirsin.
SPEC.md gereksinimleri, sınır durumlarındaki davranışı ve kabul ölçütlerini açıklamalı.
PLAN.md teknik yaklaşımı ve uygulama sırasını açıklamalı.
TASKS.md uygulanabilir bir görev listesi içermeli.
Henüz uygulamaya geçme veya diğer dosyaları değiştirme.""",
            "Şimdi bu çalışma alanında istenen davranışı uygula.",
            "Mevcut uygulama için yeni istek",
        )
    return (
        PLANNING,
        "Now implement the requested behavior in this workspace.",
        "New request for the existing implementation:",
    )


def change_prompt(root, first, follow, change):
    # This per-study choice is covered by the input seal and shared by both arms.
    policy = root / "specs/sdd-context.txt"
    mode = policy.read_text().strip() if policy.exists() else "repeat"
    if mode not in {"repeat", "change-only"}:
        raise ValueError("Unknown SDD context policy")
    prefix = first + "\n\n" if mode == "repeat" else ""
    return prefix + follow + "\n" + change


def snapshot(workspace, dest):
    regular_tree(workspace)
    shutil.copytree(
        workspace, dest, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules")
    )


def execute_change(root, row, attempt, step_runner):
    from evalcore.executors.modes import _aggregate_session_result, _staged_runner

    if step_runner is not None:
        raise ValueError("SDD needs a staged workspace")
    capture = attempt / "capture"
    task = root / "tasks" / row.task_id
    first = (task / "prompt.md").read_text().strip()
    change = (task / "change.md").read_text().strip()
    planning = row.condition_spec.get("plan_before_code", False)
    prepare, implement, follow = stage_instructions(task)
    request = change_prompt(root, first, follow, change)
    turns = []
    with stage_workspace(root, row, attempt) as staged:
        run = _staged_runner(staged)

        def step(role, prompt, persist=False, resume=None):
            folder = capture / "stages" / role
            folder.mkdir(parents=True)
            idx = len(turns) + 1
            out = run(
                TurnSpec(
                    index=idx,
                    role=role,
                    prompt=prompt,
                    persist_session=persist,
                    resume_session_id=resume,
                ),
                folder,
            )
            turns.append(
                TurnResult(
                    turn_index=idx,
                    role=role,
                    session_id=out.telemetry.session_id,
                    provider=row.provider,
                    model=row.model,
                    exit_code=out.exit_code,
                    timed_out=out.timed_out,
                    agent_seconds=out.agent_seconds,
                    telemetry=out.telemetry,
                    stderr_text=out.stderr_text,
                    capture_dir=folder,
                )
            )
            return not (
                out.timed_out
                or out.exit_code
                or out.telemetry.is_error
                or out.telemetry.terminal_subtype == "error_max_turns"
            )

        ok = True
        resume = None
        if planning:
            ok = step("prepare", first + "\n\n" + prepare, True)
            snapshot(staged.workspace, capture / "prepared")
            resume = turns[-1].session_id
            if ok and not resume:
                raise ValueError("No session ID for SDD implementation")
        if ok:
            prompt = implement if planning else first
            ok = step("implement", prompt, planning, resume)
            if ok and resume and turns[-1].session_id != resume:
                raise ValueError("Implementation did not resume the planning session")
        snapshot(staged.workspace, capture / "initial/workspace_final")
        if ok:
            staged.reset_ephemeral_session()
            step("change", request)
            if turns[-1].session_id and turns[-1].session_id in [t.session_id for t in turns[:-1]]:
                raise ValueError("Follow-up reused the first session")
        staged.finalize(
            deliverables_dir=attempt / "deliverables",
            snapshot_dir=attempt / "workspace_final",
            patch_out_path=capture / "workspace.patch",
        )
        prompts = [(t.capture_dir / "prompt.txt").read_text() for t in turns]
        (capture / "prompt.txt").write_text(prompts[0])
        return _aggregate_session_result(
            turns=turns,
            capture_dir=capture,
            prompt_sha256=sha256_text(json.dumps(prompts)),
            injection=staged.injection,
            docker_image_id=staged.image_id,
        )


def measure_change(task, attempt, manifest, final):
    capture = attempt / "capture"
    before = isolated_grade(task, capture / "initial", manifest, original_only=True)
    old = {c.id: c.passed for c in before.checks}
    after = {c.id: c.passed for c in final.checks}
    new = {k: v for k, v in after.items() if k.startswith("change_")}
    if not old or not new or set(old) != after.keys() - new.keys():
        raise ValueError("Incompatible before/after case sets")
    times = {t.role: t.agent_seconds for t in manifest.turns}
    if manifest.status == "completed":
        expected = ["implement", "change"]
        if manifest.row.condition_spec.get("plan_before_code"):
            expected.insert(0, "prepare")
        if [t.role for t in manifest.turns] != expected or any(
            t.status != "completed" or t.exit_code or t.agent_seconds <= 0 for t in manifest.turns
        ):
            raise ValueError("Missing or invalid SDD stage telemetry")
    initial = capture / "initial/workspace_final"
    prepared = capture / "prepared"

    def documents(path):
        return [
            name for name in FILES if (path / name).is_file() and (path / name).read_bytes().strip()
        ]

    def inventory(path):
        return {
            p.relative_to(path).as_posix(): sha256_file(p)
            for p in regular_tree(path)
            if p.relative_to(path).as_posix() not in FILES
        }

    changed = sorted(k for k in old if old[k] and not after[k])
    complete = manifest.status == "completed" and "change" in times
    carried = documents(initial)
    access = document_evidence(capture, manifest.provider, carried, complete)
    return {
        "planning_seconds": times.get("prepare", 0),
        "initial_seconds": times.get("prepare", 0) + times.get("implement", 0),
        "change_seconds": times.get("change"),
        "initial_checks": old,
        "final_checks": after,
        "pre_code_checkpoint": (
            len(documents(prepared)) == 3 and inventory(prepared) == inventory(task / "starter")
        )
        if prepared.exists()
        else None,
        "prepared_files": documents(prepared),
        "carried_files": carried,
        "document_access": access,
        "retained_checks": [k for k in sorted(old) if old[k] and after[k]] if complete else None,
        "regressions": changed,
        "original_pass": all(old.values()),
        "change_pass": complete and all(new.values()),
        "preserved_success": complete and all(old.values()) and all(after.values()),
    }


def summarize(records, arms, k):
    cells = []
    for key in sorted({tuple(r["profile"]) for r in records}):
        group = [r for r in records if tuple(r["profile"]) == key]
        stats = {}
        for arm in arms:
            rows = [r for r in group if r["arm"] == arm]
            timed = len(rows) == k and all(
                r["completed"] and r["change_seconds"] is not None for r in rows
            )
            stats[arm] = {
                "n": len(rows),
                "complete_timing": timed,
                "initial_mean": mean(r["initial_seconds"] for r in rows) if timed else None,
                "change_mean": mean(r["change_seconds"] for r in rows) if timed else None,
                "regressed": sum(bool(r["regressions"]) for r in rows),
                "original_pass": sum(r["original_pass"] for r in rows),
                "change_pass": sum(r["change_pass"] for r in rows),
                "preserved_success": sum(r["preserved_success"] for r in rows),
                "checkpoint_failures": sum(
                    r["pre_code_checkpoint"] is False
                    or (r["pre_code_checkpoint"] is True and len(r.get("carried_files", [])) != 3)
                    for r in rows
                ),
            }
        a, b = stats.values()
        delta = None
        if a["complete_timing"] and b["complete_timing"]:
            cost = b["initial_mean"] - a["initial_mean"]
            saved = a["change_mean"] - b["change_mean"]
            delta = {
                "upfront_seconds": round(cost, 3),
                "saved_seconds": round(saved, 3),
                "net_seconds": round(saved - cost, 3),
            }
        cells.append({"profile": key, "arms": stats, "delta": delta})
    return cells


def document_summary(records, cell):
    lines = []
    for arm in cell["arms"]:
        runs = [
            r
            for r in records
            if r["profile"] == list(cell["profile"]) and r["arm"] == arm and "document_access" in r
        ]
        if not runs:
            continue
        prepared = carried = observed = early = unclear = unseen = kept = 0
        for run in runs:
            prepared += len(run["prepared_files"]) == 3
            carried += len(run["carried_files"]) == 3
            access = run["document_access"].values()
            if any(d["content"] == "observed" for d in access):
                observed += 1
                early += any(d["before_first_edit"] is True for d in access)
                kept += bool(run["retained_checks"]) and not run["regressions"]
            elif any(d["content"] == "insufficient" for d in access):
                unclear += 1
            elif access:
                unseen += 1
        lines.append(
            f"{arm} · {len(runs)} koşuda üç belge hazırlanan {prepared}, "
            f"üç belge taşınan {carried}, en az bir belge içeriği görülen {observed}, "
            f"ilk düzenlemeden önce görülen {early}, erişim gözlenmeyen {unseen}, "
            f"kanıtı yetersiz {unclear}. "
            f"İçerik görülen koşularda önceki başarılı kontrolleri koruyan {kept}."
        )
        lines.append("")
    return lines


def change_report(root, study, config, folder):
    from evalcore.runner import verified_runs

    records = []
    for slot, m in verified_runs(root, study, complete=True):
        grade = GradeResult.model_validate_json(load_result(slot, "grade", m))
        row = m.row
        records.append(
            {
                "run": m.run_id,
                "arm": row.condition,
                "completed": m.status == "completed",
                "profile": [row.task_id, row.provider, row.model, row.effort],
                **grade.solution_performance["sdd"],
            }
        )
    cells = summarize(records, config["conditions"], config["repetitions"])
    lines = [
        f"# SDD · {study}",
        "",
        "Süreler saniye cinsinden ortalamalardır. Pozitif net değer toplam sürenin kısaldığını gösterir.",
        "Tam başarı için ilk teslim, yeni talep ve eski kontroller birlikte geçmelidir.",
        "Gerileme, ilk teslimde geçen en az bir kontrolün sonradan başarısız olmasıdır.",
        "",
    ]
    for cell in cells:
        lines.extend(
            [
                "## " + " · ".join(cell["profile"]),
                "",
                "| Kol | n | İlk aşama | Yeni talep | İlk başarı | Yeni başarı | Gerileme | Tam başarı |",
                "|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for arm, stats in cell["arms"].items():
            columns = [arm] + [
                stats[k]
                for k in (
                    "n",
                    "initial_mean",
                    "change_mean",
                    "original_pass",
                    "change_pass",
                    "regressed",
                    "preserved_success",
                )
            ]
            lines.append(
                "| "
                + " | ".join(
                    "—" if v is None else str(round(v, 3)) if isinstance(v, float) else str(v)
                    for v in columns
                )
                + " |"
            )
        d = cell["delta"]
        lines.extend(
            [
                "",
                f"İlk ek süre {d['upfront_seconds']} sn. Değişiklik tasarrufu {d['saved_seconds']} sn. Net kazanç {d['net_seconds']} sn."
                if d
                else "Eksik süre veya tekrar nedeniyle karşılaştırma yapılmadı.",
                "",
            ]
        )
        lines.extend(document_summary(records, cell))
        if any(s["checkpoint_failures"] for s in cell["arms"].values()):
            lines.extend(
                ["Kod öncesi dosya kontrolü başarısız. Müdahalenin uygulanmasını inceleyin.", ""]
            )
    lines.append(
        "Başarılı araç çıktısındaki içerik, belgenin uygulamayı yönlendirdiğini kanıtlamaz. "
        "Gözlenmeyen erişim dışlanamaz. Karşılaştırma yöntemin toplam etkisini ölçer."
    )
    (folder / "SDD.md").write_text("\n".join(lines))
    path = folder / "sdd.json"
    path.write_text(json.dumps({"cells": cells, "runs": records}, indent=2) + "\n")
    return path
