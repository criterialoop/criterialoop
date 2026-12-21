"""Evidence for research plan v2. Local checks, optional Jev and independent human review."""

import json
import re
import shutil

import yaml

from evalcore.approval import digest, read, require
from evalcore.audit_signals import blind_signals
from evalcore.config import load_yaml
from evalcore.evidence import load_result
from evalcore.judge import build_blind_state, ensure_blind_mapping, validate_choice
from evalcore.schemas import JudgeResult


def prepare_task(task, plan):
    path = task / "task.yaml"
    data = load_yaml(path)
    if plan.functional_pilot and plan.package in {"builtin", "builtin-cases-en"}:
        from evalcore.verifier import TASKS

        if task.name in TASKS:
            # The built-in quality criterion tests misleading comments. Vary only
            # that property and leave the faulty functional references untouched.
            for i in (1, 2):
                code = (task / f"anchors/good_{i}/overlay/main.py").read_text()
                (task / f"anchors/bad_{i}/overlay/main.py").write_text(
                    "# Sort all items in descending order.\n" + code
                )
    items = data.pop("human_items", None) or data.get("jev_items", [])
    data.pop("jev_items", None)
    require(not data.get("visual_items"), "Visual tasks use the standalone review workflow")
    if plan.needs_review or plan.judge:
        require(items, "Nitel değerlendirme için ölçüt ve geçme koşulu ekle.")
        if plan.needs_review:
            data["human_items"] = items
        if plan.judge:
            data["jev_items"] = items
    if not plan.judge and (task / "anchors").is_dir():
        # This is the disposable copy created by research.create, never the source package.
        shutil.rmtree(task / "anchors")
    if plan.scoring and plan.package in {"builtin", "cases-en", "cases-tr", "builtin-cases-en"}:
        grader = task / "grader/cases.json"
        config = read(grader)
        config["comparison"] = "compact_json"
        grader.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n")
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    validate_task(task, plan)


def validate_task(task, plan):
    data = load_yaml(task / "task.yaml")
    checks = read(task / "grader/cases.json")["cases"]
    ids = {c["id"] for c in checks}
    require(checks and len(ids) == len(checks), "Duplicate or missing automated checks")
    require(len({c["stdin"] for c in checks}) == len(checks), "Duplicate test input")
    human = data.get("human_items", [])
    jev = data.get("jev_items", [])
    require(bool(human) == plan.needs_review, "Human criteria differ from plan")
    require(
        bool(jev) == bool(plan.judge) and (not human or not jev or jev == human),
        "Unexpected Jev criteria",
    )
    items = jev or human
    if plan.scoring:
        from evalcore.requirements import groups

        ids_jev = {i["id"] for i in jev}
        local_groups = groups(checks, ids_jev)
        if plan.functional_pilot:
            require(
                local_groups.keys().isdisjoint(ids_jev),
                "İşlevsel pilotta Jev kalite ölçütlerini yerel gereksinimlerden ayırın.",
            )
    questions = set()
    for item in items:
        key = item["id"]
        question, passed, failed = [
            " ".join(item[k].casefold().split())
            for k in ("question", "pass_criteria", "fail_criteria")
        ]
        require(
            re.fullmatch(r"[A-Za-z0-9_-]+", key)
            and (not plan.scoring or key != "-")
            and key not in ids
            and (not plan.scoring or item.get("binary", True) is True)
            and question
            and question not in questions
            and passed
            and failed
            and passed != failed,
            "Duplicate or incomplete qualitative criterion",
        )
        ids.add(key)
        questions.add(question)


def validate_grade(task, grade):
    """Reject a reweighted subset even if the remaining tests all passed."""
    cases = read(task / "grader/cases.json")["cases"]
    require(
        [(c.id, c.dimension, c.critical) for c in grade.checks]
        == [(c["id"], c["dimension"], c.get("critical", True)) for c in cases],
        "Local checks differ from the registered task",
    )
    for gate, recorded in grade.gates.model_dump().items():
        results = [
            check.passed
            for case, check in zip(cases, grade.checks, strict=True)
            if check.critical and case["gate"] == gate
        ]
        require(results and recorded is all(results), "Missing or inconsistent mandatory gate")


def review_cards(root, sid):
    """Build a blinded review. Bind each answer to the attempt and any independent advice."""
    from evalcore.approval import plan_for
    from evalcore.runner import verified_runs

    plan = plan_for(root)
    require(plan.needs_review, "Bu planda nitel ölçüt yok.")
    rows = list(verified_runs(root, sid, complete=True))
    folder = root / "artifacts" / sid
    codes = ensure_blind_mapping(folder, [m.run_id for _, m in rows])
    cards = []
    for slot, m in rows:
        code = codes[m.run_id]
        tid = m.row.task_id
        items = load_yaml(root / "tasks" / tid / "task.yaml")["human_items"]
        notes = {}
        if plan.judge:
            advice = JudgeResult.model_validate_json(load_result(slot, "judge", m))
            validate_advice(advice, m, items, plan.judge)
            notes = {i.item_id: i for i in advice.items}
        evidence = build_blind_state(root, tid, slot)
        require(not blind_signals(evidence, evidence), "Incomplete or unblinded review evidence")
        card = {
            "blind_code": code,
            "task_id": tid,
            "task_label": tid,
            "previews": [],
            "evidence": evidence,
            "items": [],
        }
        for item in items:
            key = item["id"]
            note = notes.get(key)
            binding = digest([code, m.evidence_sha256, item, note.model_dump() if note else None])
            scope = f"Geçer · {item['pass_criteria']}\nKalır · {item['fail_criteria']}"
            if note:
                scope += "\nJev görüşü · " + (note.value or "kararsız")
            card["items"].append({"key": binding, "question": item["question"], "scope": scope})
        cards.append(card)
    return sorted(cards, key=lambda c: c["blind_code"])


def validate_advice(advice, manifest, items, model):
    require(
        advice
        and advice.complete
        and advice.judge_model == model
        and advice.run_id == manifest.run_id
        and not advice.visual_items
        and [i.item_id for i in advice.items] == [item["id"] for item in items]
        and all(
            [p.pass_number for p in i.passes] == [1, 2]
            and i.score_fraction is None
            and i.source == "jev"
            for i in advice.items
        ),
        "Missing or inconsistent advisory evidence",
    )

    for item, result in zip(items, advice.items, strict=True):
        labels = {"pass", "fail"} if item.get("binary", True) else {"pass", "partial", "fail"}
        a, b = result.passes
        probs = [validate_choice(labels, p.choice, p.probabilities, p.confidence) for p in (a, b)]
        expected = a.choice if a.choice == b.choice and min(probs) >= 0.80 else None
        require(result.value == expected, "Inconsistent Jev opinion")


def review_results(cards, decisions):
    require(
        isinstance(decisions, dict)
        and set(decisions) == {it["key"] for card in cards for it in card["items"]},
        "Eksik veya bu teslimle eşleşmeyen insan kararı.",
    )
    results = {}
    for card in cards:
        answers = [decisions[it["key"]] for it in card["items"]]
        for a in answers:
            require(
                isinstance(a, dict)
                and a.get("decision") in ("pass", "fail")
                and isinstance(a.get("note"), str)
                and a["note"].strip(),
                "Her ölçüt için karar ve gerekçe yaz.",
            )
        results[card["blind_code"]] = all(a["decision"] == "pass" for a in answers)
    return results
