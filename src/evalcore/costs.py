"""Versioned USD scenarios. All token inputs here are disjoint billable buckets."""

from collections import defaultdict
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from evalcore.approval import digest, require
from evalcore.config import load_pricing_spec
from evalcore.research import Strict

KEYS = ("input", "cache_write", "cache_read", "output")
Money = Annotated[float, Field(ge=0, le=1_000_000)]
Count = Annotated[int, Field(ge=0, le=1_000_000_000)]


class Rates(Strict):
    input: Money | None = None
    cache_write: Money | None = None
    cache_read: Money | None = None
    output: Money | None = None


class Usage(Strict):
    input: Count
    cache_write: Count
    cache_read: Count
    output: Count


class Scenario(Strict):
    version: Literal[1] = 1
    subscription_only: bool = False
    auto_wait: bool = False
    rates: dict[str, Rates]
    # One optional per-agent-step assumption per profile, in plan order.
    usage: list[Usage | None]
    jev: Money | None = None
    jev_input_per_mtok: Money | None = None
    jev_input_tokens: int | None = Field(default=None, gt=0, le=1_000_000_000)
    cap: Money | None = None
    step_hold: Money | None = None
    reserve: int = Field(default=0, ge=0, le=90)

    @model_validator(mode="after")
    def precision(self):
        if self.jev_input_per_mtok is not None and self.jev is not None:
            raise ValueError("Jev için sabit fiyat veya token fiyatından yalnız birini gir.")
        if self.jev_input_tokens is not None and self.jev_input_per_mtok is None:
            raise ValueError("Jev girdi tokenı fiyatı eksik.")
        for x in [
            self.jev,
            self.jev_input_per_mtok,
            self.cap,
            self.step_hold,
            *(x for r in self.rates.values() for x in r.model_dump().values()),
        ]:
            if x is not None and Decimal(str(x)).as_tuple().exponent < -6:
                raise ValueError("USD için en fazla altı ondalık basamak kullan.")
        return self

    def check(self, plan, *, save=False):
        require(
            set(self.rates) == {p.id for p in plan.profiles}
            and len(self.usage) == len(plan.profiles),
            "Fiyatlar ve profiller planla eşleşmiyor.",
        )
        if self.subscription_only:
            require(
                all(p.provider in {"claude", "codex"} for p in plan.profiles),
                "Abonelik denetimi yalnızca Claude ve Codex profillerinde kullanılabilir.",
            )
        if save and self.cap is not None:
            require(
                self.step_hold and self.step_hold <= self.cap,
                "Her ajan adımı için sınır içinde pozitif bir pay ayır.",
            )
            require(
                (not plan.judge or self.jev_estimate() is not None)
                and all(None not in r.model_dump().values() for r in self.rates.values()),
                "Sınırı etkinleştirmek için tüm fiyatları ve token bazlı Jev için istek başına girdi tahminini gir.",
            )
        return self

    def jev_cost(self, tokens):
        if self.jev is not None:
            return Decimal(str(self.jev))
        if (
            self.jev_input_per_mtok is None
            or type(tokens) is not int
            or not 0 <= tokens <= 1_000_000_000
        ):
            return None
        return Decimal(str(self.jev_input_per_mtok)) * tokens / 1_000_000

    def jev_estimate(self):
        return self.jev_cost(self.jev_input_tokens)

    def fingerprint(self, plan):
        data = self.model_dump()
        # Keep existing revision keys and ledger bindings valid for flat prices.
        if self.jev_input_per_mtok is None:
            del data["jev_input_per_mtok"], data["jev_input_tokens"]
        for key in ("auto_wait", "subscription_only"):
            if not data[key]:
                del data[key]
        return digest([plan.model_dump(), data])


def defaults(root, plan):
    spec = load_pricing_spec(root)
    require(
        spec.get("currency") == "USD" and spec.get("schema_version") == 1,
        "USD fiyat sürümü desteklenmiyor.",
    )
    models = spec["models"]
    rates = {
        p.id: Rates(**{k: models.get(p.id, {}).get(k + "_per_mtok") for k in KEYS})
        for p in plan.profiles
    }
    tariff = spec.get("judges", {}).get(plan.judge)
    if isinstance(tariff, dict):
        require(set(tariff) == {"input_per_mtok"}, "Jev fiyat birimi desteklenmiyor.")
        return Scenario(
            rates=rates,
            usage=[None] * len(plan.profiles),
            jev_input_per_mtok=tariff["input_per_mtok"],
        )
    return Scenario(rates=rates, usage=[None] * len(plan.profiles), jev=tariff)


def buckets(provider, tokens):
    if tokens is None:
        return None
    raw = [
        tokens.input_tokens,
        tokens.cache_creation_input_tokens,
        tokens.cache_read_input_tokens,
        tokens.output_tokens,
    ]
    if provider == "codex":
        raw[0] -= raw[2]
    if min(raw) < 0 or max(raw) > 1_000_000_000:
        return None
    return Usage(**dict(zip(KEYS, raw, strict=True)))


def price(rate, usage):
    if rate is None or usage is None:
        return None
    total = Decimal(0)
    for k, count in usage.model_dump().items():
        val = getattr(rate, k)
        if count and val is None:
            return None
        total += count * Decimal(str(val or 0))
    return total / 1_000_000


def pilot_samples(root, plan):
    """Only sealed, complete, approved pilot data. Never use main outcomes."""
    from evalcore import approval
    from evalcore.runner import verified_runs

    if not (root / "artifacts" / plan.pilot / "calibration.json").is_file():
        return {}
    _, _, latest, *_ = approval.history(root, plan)
    if not all(latest.get(t) in approval.ACCEPT for t in plan.task_ids):
        return {}
    samples = defaultdict(list)
    for _, m in verified_runs(root, plan.pilot, complete=True):
        r = m.row
        key = (r.provider, r.model, r.effort, r.condition)
        turns = [buckets(t.provider, t.tokens) for t in m.turns]
        if (
            len(turns) != (1 + int(plan.sdd) + int(plan.sdd and r.condition == plan.arms[1].id))
            or None in turns
            or any(t.model != r.model or t.provider != r.provider for t in m.turns)
            or m.status != "completed"
        ):
            samples[key].append(None)
        else:
            samples[key].append((turns, m.agent_seconds))
    return samples


def forecast(plan, scenario, samples, *, questions=None, pilot_repeats=None):
    # A design can target more questions than its source pilot actually observed.
    q = len(plan.task_ids) if questions is None else questions
    pilot_k = plan.pilot_repeats if pilot_repeats is None else pilot_repeats
    rows = []
    phases = {"anchors": [], "pilot": [], "main": []}
    for i, profile in enumerate(plan.profiles):
        rate = scenario.rates[profile.id]
        for j, arm in enumerate(plan.arms):
            count = 1 + int(plan.sdd) + int(arm.method == "sdd")
            key = (profile.provider, profile.id, profile.effort, arm.id)
            observed = samples.get(key, [])
            pilot_cases = plan.pilot_count(q, i, j)
            mean_seconds = None
            mean_usage = None
            if (
                observed
                and None not in observed
                and len(observed) == plan.pilot_count(len(plan.task_ids), i, j) * plan.pilot_repeats
            ):
                source = "pilot"
                mean_usage = {
                    k: round(
                        sum(getattr(u, k) for turns, _ in observed for u in turns) / len(observed),
                        2,
                    )
                    for k in KEYS
                }
                costs = []
                for turns, _ in observed:
                    charges = [price(rate, u) for u in turns]
                    costs.append(None if None in charges else sum(charges))
                times = [t for _, t in observed]
                if None not in times:
                    mean_seconds = round(sum(times) / len(times), 2)
            else:
                source = "manual" if scenario.usage[i] else "unknown"
                u = scenario.usage[i]
                if u:
                    mean_usage = {k: v * count for k, v in u.model_dump().items()}
                step = price(rate, u)
                costs = [None if step is None else step * count]
            triple = None if None in costs else (min(costs), sum(costs) / len(costs), max(costs))
            row = {
                "profile": i,
                "arm": arm.id,
                "steps": count,
                "source": source,
                "seconds": mean_seconds,
                "usage": mean_usage,
            }
            for stage, repeats in (("pilot", pilot_k), ("main", plan.main_repeats)):
                runs = (pilot_cases if stage == "pilot" else q) * repeats
                row[stage + "_runs"] = runs
                values = [v * runs for v in triple] if triple else None
                if not runs:
                    values = [Decimal(0)] * 3
                phases[stage].append(values)
                row[stage] = float(values[1]) if values else None
            rows.append(row)
    result = {}
    per_request = scenario.jev_estimate()
    for stage, parts in phases.items():
        if not plan.judge:
            requests = 0
        elif stage == "anchors":
            requests = 8 * q
        else:
            requests = 2 * sum(row[stage + "_runs"] for row in rows)
        jev = (None if per_request is None else per_request * requests) if requests else Decimal(0)
        parts.append([jev] * 3 if jev is not None else None)
        result[stage] = dict(
            requests=requests, jev=float(jev) if jev is not None else None, **subtotal(parts)
        )
    all_parts = [v for parts in phases.values() for v in parts]
    total = subtotal(all_parts)
    target = None
    if total["complete"]:
        target = float(Decimal(str(total["mean"])) * 100 / (100 - scenario.reserve))
    return {"rows": rows, "phases": result, "total": total, "with_reserve": target}


def subtotal(parts):
    known = [x for x in parts if x is not None]
    return dict(
        complete=len(known) == len(parts),
        **{
            k: float(sum(v[i] for v in known)) if known else None
            for i, k in enumerate(("low", "mean", "high"))
        },
    )
