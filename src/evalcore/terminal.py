"""User-run Studio commands. No model dispatch from an HTTP handler."""

import argparse
import json
import os
import shlex
import sys
from datetime import UTC, datetime
from pathlib import Path

from evalcore import approval
from evalcore.approval import digest, read, require
from evalcore.config import project_root, sha256_file
from evalcore.evidence import load_result
from evalcore.runner import load_or_verify_freeze, verified_runs
from evalcore.scheduler.provider import atomic_write_json
from evalcore.spending import SpendStop

AGENTS = {"first", "retry", "run"}
EXTERNAL = AGENTS | {"anchors", "judge", "check"}


def _args(plan, state):
    from evalcore.studio import command

    action = state["action"]
    require(action in EXTERNAL, "Bu aşama için terminal komutu yok.")
    sid = plan.pilot if state["phase"] == "pilot" else plan.main
    (args,) = command(action, sid, auto_wait=state["execution"]["auto_wait"])
    return sid, args


def _key(root, state):
    return digest([str(root), state["revision_key"]])[:24]


def render(root, plan, state, tmux=False):
    """Quote paths for the outer shell and the Bash process independently."""
    _, argv = _args(plan, state)
    key = _key(root, state)
    flags = (
        ["--subscription-only"]
        if state["action"] in AGENTS and state["execution"]["subscription_only"]
        else []
    )
    executable = [sys.executable, "-B", "-P", "-m", "evalcore.cli", "terminal", *flags, key, *argv]
    path = Path(__file__).resolve().parents[1]
    script = (
        "cd -- "
        + shlex.quote(str(root))
        + " && export PYTHONPATH="
        + shlex.quote(str(path))
        + " && exec "
        + shlex.join(executable)
    )
    cmd = ["bash", "-c", script]
    session = "evalcore-" + key[:12]
    if tmux:
        cmd = ["tmux", "new-session", "-s", session, *cmd]
    return {"key": key, "command": shlex.join(cmd), "session": session if tmux else None}


def _folder(root):
    from evalcore.studio import safe

    return safe(root / "artifacts" / "terminal")


def _write(folder, record):
    data = {**record, "seal": digest(record)}
    atomic_write_json(
        folder / (record["key"] + ".json"), json.dumps(data, ensure_ascii=False) + "\n"
    )


def latest(root):
    folder = _folder(root)
    paths = sorted(
        (p for p in folder.glob("*.json") if p.is_file() and not p.is_symlink()),
        key=lambda p: p.stat().st_mtime_ns,
    )
    return paths[-1].stem if paths else None


def _summary(root, plan, record):
    """Validate the CLI result against the current sealed records. Never serve raw sessions."""
    from evalcore.anchor_check import review_anchors
    from evalcore.studio import stage_state

    sid = record["sid"]
    action = record["action"]
    folder = root / "artifacts" / sid
    require(sid in (plan.pilot, plan.main) and action in EXTERNAL, "Geçersiz terminal aşaması.")

    load_or_verify_freeze(root, sid)
    require(record["lock"] == sha256_file(folder / "freeze.lock.json"), "Plan kilidi değişti.")
    code = record["exit"]
    if code not in (0, 1) or (code == 1 and action not in {"check", "anchors"}):
        return False, {
            75: "Kota bekleniyor.",
            76: "Çalışma aralığı kapalı.",
            78: "Hesap veya bütçe kontrolü gerekli.",
        }.get(code, "Komut tamamlanamadı. Terminali kontrol et.")
    if action == "anchors":
        report = review_anchors(root)
        require(report["state"] in ("passed", "failed"), "Jev kayıtları eksik veya bozuk.")
        stats = report["diagnostics"]
        ok = code == 0 and report["state"] == "passed"
        return ok, (
            "Kalibrasyon geçti." if ok else "Kalibrasyon geçmedi."
        ) + f" {stats['passed_examples']}/{stats['examples']} örnek geçti."
    if action == "check":
        approval.history(root, plan)
        return code == 0, "Pilot kalibrasyonu kaydedildi. Kararlar bölümünü incele."
    entries = list(verified_runs(root, sid, complete=action == "judge"))
    if action == "judge":
        for slot, m in entries:
            load_result(slot, "judge", m)
        require(len(entries) == record["before"]["runs"], "Eksik Jev kaydı.")
        return True, f"{len(entries)} teslimin Jev kaydı doğrulandı."
    counts = stage_state(folder)
    expected = (
        record["before"]["runs"]
        + record["volume"]
        - (record["before"]["errors"] if action == "retry" else 0)
    )
    require(
        counts["runs"] == expected and len(entries) + counts["errors"] == expected,
        "Koşu kayıtları beklenen sayıyla eşleşmiyor.",
    )
    statuses = counts["statuses"]
    return not counts["errors"], (
        f"{len(entries)} koşu kaydı doğrulandı. "
        f"{statuses.get('completed', 0)} tamamlandı, {statuses.get('timeout', 0)} zaman aşımı, "
        f"{statuses.get('budget_exhausted', 0)} bütçe sınırı, {counts['errors']} altyapı hatası."
    )


def inspect_log(root, plan, key):
    import re

    require(isinstance(key, str) and re.fullmatch("[a-f0-9]{24}", key), "Geçersiz kayıt.")
    path = _folder(root) / (key + ".json")
    require(
        path.is_file() and not path.is_symlink(),
        "Terminal kaydı henüz yok. Komutu çalıştırıp bitmesini bekle.",
    )
    log = read(path)
    seal = log.pop("seal")
    require(log["key"] == key and digest(log) == seal, "Terminal kaydı değişti.")
    require(log["exit"] is not None, "Komut çalışıyor veya kesildi. Terminali kontrol et.")
    ok, message = _summary(root, plan, log)
    return {
        "ok": ok,
        "action": log["action"],
        "phase": log["phase"],
        "exit": log["exit"],
        "ended": log["ended"],
        "message": message,
    }


def run_from_terminal(args):
    from evalcore.studio import ERRORS

    try:
        return _invoke(args)
    except ERRORS:
        print("Komut ya da plan güncel değil. Studio’dan güncel komutu al.", file=sys.stderr)
        return 2


def _invoke(args):
    """Recompute the allowed argv under lock. Never execute user-provided shell text."""
    import fcntl

    from evalcore import studio
    from evalcore.cli import build_parser

    root = project_root()
    folder = _folder(root)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    mutex = folder / ".active"
    with os.fdopen(os.open(mutex, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Bu çalışmada başka bir terminal işlemi sürüyor.", file=sys.stderr)
            return 2
        plan = studio.study_plan(root)
        state = studio.status(root, plan)
        require(args.key == _key(root, state), "Komut güncel değil. Studio’dan yeni komut al.")
        sid, argv = _args(plan, state)
        restricted = state["action"] in AGENTS and state["execution"]["subscription_only"]
        require(
            args.subscription_only == restricted and args.argv == argv, "Plan ile komut uyuşmuyor."
        )
        before = state["phases"][state["phase"]]
        record = {
            "key": args.key,
            "sid": sid,
            "phase": state["phase"],
            "action": state["action"],
            "volume": state["volume"],
            "before": {"runs": before["runs"], "errors": before["errors"]},
            "started": datetime.now(UTC).isoformat(),
            "exit": None,
            "lock": sha256_file(root / "artifacts" / sid / "freeze.lock.json"),
        }
        cli = build_parser().parse_args(argv)
        _write(folder, record)
        code = 2
        try:
            code = cli.func(cli)
        except KeyboardInterrupt:
            code = 130
        except SpendStop as exc:
            code = 78
            print(exc, file=sys.stderr)
        except studio.ERRORS:
            print("İşlem durdu. Studio’da kanıt ve bütçe kayıtlarını kontrol et.", file=sys.stderr)
        finally:
            record.update(exit=code, ended=datetime.now(UTC).isoformat())
            _write(folder, record)
        print("Studio → Tamamlandı · Kayıtları oku")
        return code


def register(sub):
    p = sub.add_parser("terminal", help="Run the exact command prepared by Studio")
    p.add_argument("key")
    p.add_argument("--subscription-only", action="store_true")
    p.add_argument("argv", nargs=argparse.REMAINDER)
    p.set_defaults(func=run_from_terminal)
