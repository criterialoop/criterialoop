"""Read sealed Jev examples without a key, a provider, or a write to the study."""

import hashlib
import json

from evalcore.config import load_study_spec, load_yaml
from evalcore.judge import (
    _build_jev_questions,
    build_anchor_blind_state,
    load_task_judge_items,
    matching_request,
    validate_jev_response,
)


def read_pass(folder, prefix, endpoint, payload):
    paths = [
        folder / f"{prefix}.{suffix}" for suffix in ("request.json", "response.json", "sha256")
    ]
    if any(p.is_symlink() for p in paths):
        raise ValueError("Unsafe cache")
    request, response, seal = paths
    stored = json.loads(request.read_bytes())
    if not matching_request(stored, payload):
        raise ValueError("Request or option order changed")
    binding = hashlib.sha256(json.dumps([endpoint, payload], sort_keys=True).encode()).hexdigest()
    raw = response.read_bytes()
    checksum = hashlib.sha256(raw).hexdigest()
    if seal.read_text() != binding + " " + checksum:
        raise ValueError("Invalid seal")
    return validate_jev_response(payload, json.loads(raw)), checksum


def diagnostics(items, threshold):
    """Count related passes separately from examples. No independence assumption."""
    examples = {(x["task"], x["anchor"]) for x in items}
    failed = {(x["task"], x["anchor"]) for x in items if x["issues"]}
    valid = [(x["expected"], p) for x in items for p in x["passes"] if "choice" in p]
    pairs = [x["passes"] for x in items if all("choice" in p for p in x["passes"])]
    return {
        "examples": len(examples),
        "passed_examples": len(examples - failed),
        "valid_choices": len(valid),
        "correct_choices": sum(p["choice"] == y for y, p in valid),
        "below_threshold": sum(p["probability"] < threshold for _, p in valid),
        "complete_pairs": len(pairs),
        "consistent_pairs": sum(a["choice"] == b["choice"] for a, b in pairs),
    }


def review_anchors(root):
    spec = load_study_spec(root)
    cfg = spec.get("judge")
    if not cfg:
        return {"state": "disabled", "items": []}
    if (
        cfg.get("passes") != 2
        or cfg.get("reverse_pass_two") is not True
        or cfg.get("min_probability") != 0.8
        or not spec.get("tasks")
    ):
        return {"state": "invalid", "items": []}

    cache = root / "artifacts/anchor-calibration"
    items, checksums = [], []
    errors = set()
    for task in spec["tasks"]:
        tid = task["id"]
        criteria, _ = load_task_judge_items(root, tid)
        folder = cache / tid
        anchors = sorted(d for d in (root / "tasks" / tid / "anchors").glob("*") if d.is_dir())
        if (
            len(anchors) != 4
            or not criteria
            or len({c["id"] for c in criteria}) != len(criteria)
            or any(d.is_symlink() for d in (cache.parent, cache, folder, *anchors))
        ):
            return {"state": "invalid", "items": []}
        for anchor in anchors:
            expected = load_yaml(anchor / "expected.yaml").get("expected")
            state = build_anchor_blind_state(root, tid, anchor)
            passes = []
            first = _build_jev_questions(criteria, reverse=False)
            if (
                not isinstance(expected, dict)
                or expected.keys() != first.keys()
                or any(
                    not isinstance(expected[k], str) or expected[k] not in q["criteria"]
                    for k, q in first.items()
                )
            ):
                return {"state": "invalid", "items": []}
            for number, questions in enumerate(
                (first, _build_jev_questions(criteria, reverse=True)), 1
            ):
                payload = {"model": cfg["model"], "state": state, "questions": questions}
                try:
                    answers, checksum = read_pass(
                        folder, f"{anchor.name}.pass{number}", cfg["endpoint"], payload
                    )
                    passes.append(answers)
                    checksums.append(checksum)
                except FileNotFoundError:
                    passes.append({k: {"error": "missing"} for k in questions})
                except (ValueError, TypeError, KeyError, OSError):
                    passes.append({k: {"error": "invalid"} for k in questions})
            for key, label in expected.items():
                pair = [p[key] for p in passes]
                issues = []
                for p in pair:
                    if "error" in p:
                        issues.append(p["error"])
                    else:
                        if p["choice"] != label:
                            issues.append("wrong_choice")
                        if p["probability"] < cfg["min_probability"]:
                            issues.append("low_probability")
                if all("choice" in p for p in pair) and pair[0]["choice"] != pair[1]["choice"]:
                    issues.append("disagreement")
                errors.update(issues)
                items.append(
                    {
                        "task": tid,
                        "anchor": anchor.name,
                        "id": key,
                        "expected": label,
                        "passes": pair,
                        "issues": sorted(set(issues)),
                    }
                )

    if "invalid" in errors:
        status = "invalid"
    elif "missing" in errors:
        status = "incomplete"
        if (
            not checksums
            and not (cache.parent / "studio-anchors.json").exists()
            and not any(p.is_file() or p.is_symlink() for p in cache.rglob("*"))
        ):
            # A failed first dispatch may have a ledger entry but no saved response.
            from evalcore.spending import ledger, paths

            _, db = paths(root)
            status = "pending"
            if db.exists():
                with ledger(db) as con:
                    if con.execute("SELECT 1 FROM calls WHERE phase='anchors' LIMIT 1").fetchone():
                        status = "incomplete"
    else:
        status = "failed" if errors else "passed"
    return {
        "state": status,
        "items": items if status != "pending" else [],
        "responses": len(checksums),
        "diagnostics": diagnostics(items, cfg["min_probability"]),
        "evidence": hashlib.sha256("".join(checksums).encode()).hexdigest(),
    }


def require_anchors(root):
    report = review_anchors(root)
    if report["state"] != "passed":
        raise ValueError(
            "Jev kalibrasyonu geçmedi. Kayıtları criterialoop calibrate-anchors --offline ile incele."
        )
    return report["evidence"]


def functional_allowed(state):
    """Closed on damaged or incomplete evidence, independent of a valid negative verdict."""
    return state in ("pending", "failed", "passed")
