"""Local per-revision ledger shared by the CLI, Studio and parallel providers."""

import json
import sqlite3
from contextlib import closing, contextmanager, nullcontext
from decimal import ROUND_CEILING, Decimal

from evalcore.approval import digest, plan_for, read, require
from evalcore.costs import Scenario, buckets, defaults, forecast, pilot_samples, price
from evalcore.scheduler.provider import atomic_write_json

SCALE = 1_000_000_000
STOP = "Harcama sınırı"


class SpendStop(ValueError):
    pass


def units(amount):
    return int((Decimal(str(amount)) * SCALE).to_integral_value(rounding=ROUND_CEILING))


def paths(root):
    policy = root / "specs/spending.json"
    db = root / "artifacts/spending.sqlite3"
    for path in (policy, db):
        require(not path.is_symlink() and not path.parent.is_symlink(), "Güvensiz maliyet dosyası.")
    return policy, db


def execution_options(root):
    policy, _ = paths(root)
    if not policy.exists():
        return {"subscription_only": False, "auto_wait": False}
    cfg = settings(root, plan_for(root))
    return {"subscription_only": cfg.subscription_only, "auto_wait": cfg.auto_wait}


def settings(root, plan):
    policy, db = paths(root)
    if not policy.exists():
        return defaults(root, plan)
    require(db.is_file() and db.stat().st_size > 0, "Harcama kaydı eksik. Yedekten geri yükle.")
    saved = read(policy)
    cfg = Scenario.model_validate(saved["scenario"]).check(plan, save=True)
    require(saved["key"] == cfg.fingerprint(plan), "Plan veya fiyat sürümü değişti.")
    return cfg


@contextmanager
def ledger(db, *, write=False, create=False):
    try:
        mode = "rwc" if create else "rw" if write else "ro"
        with (
            closing(
                sqlite3.connect(db.absolute().as_uri() + "?mode=" + mode, uri=True, timeout=15)
            ) as conn,
            conn,
        ):
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if create:
                conn.execute("CREATE TABLE IF NOT EXISTS binding (key TEXT NOT NULL)")
                conn.execute("""CREATE TABLE IF NOT EXISTS calls (
                    id INTEGER PRIMARY KEY, phase TEXT NOT NULL, kind TEXT NOT NULL,
                    name TEXT NOT NULL, ref TEXT NOT NULL, retry INTEGER NOT NULL,
                    hold INTEGER NOT NULL, amount INTEGER, status TEXT NOT NULL,
                    created TEXT DEFAULT CURRENT_TIMESTAMP)""")
                conn.execute("CREATE INDEX IF NOT EXISTS by_ref ON calls(ref)")
            yield conn
    except sqlite3.Error as exc:
        raise SpendStop("Harcama kaydı okunamadı. İşlem durduruldu.") from exc


def check_binding(conn, key):
    if conn.execute("SELECT key FROM binding").fetchall() != [(key,)]:
        raise SpendStop("Harcama kaydı fiyat sürümüyle eşleşmiyor.")


def install(root, plan, cfg, prior):
    policy, db = paths(root)
    # Canonicalize edited amounts before hashing so integer USD values round-trip.
    cfg = Scenario.model_validate(cfg.model_dump()).check(plan, save=True)
    require(settings(root, plan).fingerprint(plan) == prior, "Ayarlar değişti. Yenile.")
    require(not any(db.parent.glob("*/freeze.lock.json")), "Sabitlenen plan için yeni sürüm aç.")
    db.parent.mkdir(parents=True, exist_ok=True)
    with ledger(db, write=True, create=True) as con:
        require(settings(root, plan).fingerprint(plan) == prior, "Ayarlar değişti. Yenile.")
        require(
            not any(db.parent.glob("*/freeze.lock.json"))
            and not con.execute("SELECT 1 FROM calls LIMIT 1").fetchone(),
            "Sabitlenen veya kullanılmış plan için yeni sürüm aç.",
        )
        key = cfg.fingerprint(plan)
        con.execute("DELETE FROM binding")
        con.execute("INSERT INTO binding VALUES (?)", (key,))
        atomic_write_json(
            policy,
            json.dumps({"key": key, "scenario": cfg.model_dump()}, indent=2, sort_keys=True) + "\n",
        )


def totals(con):
    return con.execute("""SELECT phase,kind,name,COUNT(*),SUM(retry),SUM(amount),
                    SUM(status='unknown'),SUM(status='pending'),SUM(hold),
                    SUM(CASE WHEN retry=0 THEN COALESCE(amount,hold) ELSE 0 END)
                    FROM calls GROUP BY phase,kind,name""").fetchall()


def amounts(rows, cfg):
    used = sum(r[5] or 0 for r in rows)
    held = sum(r[8] for r in rows)
    regular = sum(r[9] for r in rows)
    unknown = sum(r[6] for r in rows)
    pending = sum(r[7] for r in rows)
    limit = units(cfg.cap) if cfg.cap is not None else None
    remaining = None if limit is None else limit - used - held
    ordinary = (
        None if limit is None else min(remaining, limit * (100 - cfg.reserve) // 100 - regular)
    )
    return used, held, unknown, pending, remaining, ordinary


def summary(rows, cfg):
    used, held, unknown, pending, remaining, ordinary = amounts(rows, cfg)
    return {
        "spent": used / SCALE if not rows or any(r[5] is not None for r in rows) else None,
        "held": held / SCALE,
        "pending": pending,
        "unknown": unknown,
        "remaining": remaining / SCALE if remaining is not None and not unknown else None,
        "regular": ordinary / SCALE if ordinary is not None and not unknown else None,
        "cap": cfg.cap,
        "rows": [
            {
                "phase": r[0],
                "kind": r[1],
                "name": r[2],
                "calls": r[3],
                "retries": r[4],
                "usd": r[5] / SCALE if r[5] is not None else None,
                "unknown": r[6],
                "pending": r[7],
            }
            for r in rows
        ],
    }


def balance(root, plan, cfg=None):
    cfg = cfg or settings(root, plan)
    _, db = paths(root)
    if not db.exists():
        return summary([], cfg)
    with ledger(db) as con:
        check_binding(con, cfg.fingerprint(plan))
        return summary(totals(con), cfg)


def dashboard(root, plan, body):
    from evalcore.runner import collect_study_hashes

    policy, db = paths(root)
    active = settings(root, plan)
    current = active.fingerprint(plan)
    cfg = Scenario.model_validate(body["scenario"]).check(plan) if "scenario" in body else active
    if body["op"] == "save_costs":
        require(body.get("confirm") == "KAYDET" and "scenario" in body, "Kayıt onayı gerekli.")
        install(root, plan, cfg, body["key"])
        active = cfg
        current = cfg.fingerprint(plan)
    frozen = any(db.parent.glob("*/freeze.lock.json"))
    if frozen:
        require(
            read(db.parent / "smoke.json")["inputs"] == digest(collect_study_hashes(root)),
            "Sabitlenen girdiler değişti. Kanıtları incele.",
        )
    actual = balance(root, plan, active)
    return {
        "scenario": cfg.model_dump(),
        "key": current,
        "preview": cfg.fingerprint(plan),
        "currency": "USD",
        "revision": plan.revision,
        "agent_steps": plan.costs["agent_steps"],
        "saved": policy.is_file(),
        "locked": frozen or bool(actual["rows"]),
        "actual": actual,
        "estimate": forecast(plan, cfg, pilot_samples(root, plan)),
    }


@contextmanager
def charge(root, study, kind, name, identity):
    """Serialize capped calls across processes so a large step cannot race a second provider."""
    import fcntl

    policy, db = paths(root)
    if not (root / "specs/plan.yaml").exists() and not policy.exists() and not db.exists():
        yield _Charge(root, study, kind, name, identity)
        return
    lock = db.with_suffix(".lock")
    require(not lock.is_symlink(), "Güvensiz harcama kilidi.")
    db.parent.mkdir(parents=True, exist_ok=True)
    capped = settings(root, plan_for(root)).cap is not None
    with lock.open("a") if capped else nullcontext() as fh:
        if fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
        with _Charge(root, study, kind, name, identity) as call:
            yield call


class _Charge:
    """Reserve before dispatch. A killed process leaves its hold visible and blocks a capped plan."""

    def __init__(self, root, study, kind, name, identity):
        self.root = root
        self.study = study
        self.kind = kind
        self.name = name
        self.ref = digest([study, kind, identity])
        self.id = None
        self.amount = None

    def __enter__(self):
        policy, db = paths(self.root)
        plan = plan_for(self.root)
        phase = {plan.pilot: "pilot", plan.main: "main", None: "anchors"}[self.study]
        cfg = settings(self.root, plan)
        key = cfg.fingerprint(plan)
        if self.kind == "jev" and (not plan.judge or self.name != plan.judge):
            raise SpendStop("Bu planda Jev çağrısına izin yok.")
        self.judge_model = plan.judge
        self.cfg = cfg
        self.db = db
        db.parent.mkdir(parents=True, exist_ok=True)
        with ledger(db, write=True, create=not policy.exists()) as con:
            if not policy.exists() and not con.execute("SELECT 1 FROM binding").fetchone():
                con.execute("INSERT INTO binding VALUES (?)", (key,))
            check_binding(con, key)
            retry = bool(
                con.execute("SELECT 1 FROM calls WHERE ref=? LIMIT 1", (self.ref,)).fetchone()
            )
            hold = 0
            if cfg.cap is not None:
                if self.kind == "jev":
                    if self.name != plan.judge:
                        raise SpendStop("Jev fiyatı eksik.")
                    hold = units(cfg.jev_estimate())
                else:
                    if self.name not in cfg.rates:
                        raise SpendStop("Model fiyatı eksik.")
                    hold = units(cfg.step_hold)
                _, _, unknown, pending, remaining, ordinary = amounts(totals(con), cfg)
                left = remaining if retry else ordinary
                if unknown or pending or left <= 0 or left < hold:
                    raise SpendStop(STOP + " veya bekleyen işlem. Maliyet ekranını incele.")
            self.id = con.execute(
                """INSERT INTO calls
                (phase,kind,name,ref,retry,hold,status) VALUES (?,?,?,?,?,?,'pending')""",
                (phase, self.kind, self.name, self.ref, retry, hold),
            ).lastrowid
        return self

    def agent(self, provider, telemetry, success):
        if (
            self.id is not None
            and success
            and all(
                m == self.name or m.startswith(self.name + "-") for m in telemetry.actual_models
            )
        ):
            self.amount = price(self.cfg.rates.get(self.name), buckets(provider, telemetry.tokens))

    def judge(self, response):
        if self.id is None or self.cfg.jev_input_per_mtok is None:
            return
        if isinstance(response, dict) and response.get("model") == self.name:
            usage = response.get("usage")
            if isinstance(usage, dict) and self.name == self.judge_model:
                self.amount = self.cfg.jev_cost(usage.get("input_tokens"))

    def __exit__(self, exc_type, *_):
        if self.id is None:
            return
        if self.kind == "jev" and exc_type is None and self.cfg.jev is not None:
            self.amount = self.cfg.jev
        amount = units(self.amount) if self.amount is not None else None
        with ledger(self.db, write=True) as con:
            cursor = con.execute(
                """UPDATE calls SET amount=?, hold=0, status=?
                 WHERE id=? AND status='pending'""",
                (amount, "known" if amount is not None else "unknown", self.id),
            )
            require(cursor.rowcount == 1, "Harcama kaydı değişti.")
