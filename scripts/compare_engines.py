"""Replay V2 and V3 side by side. Requires git archive of 8c4dc0d (see docs)."""

import argparse
import hashlib
import importlib.util
import json
import math
import platform
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np
import scipy
from fresh_cases import DRAWS, FRESH, SEED, arrays
from scipy.stats import binomtest, t

from evalcore import reliability as engine
from evalcore import simulation as sim
from evalcore.research import RuntimeBound

V2_HASH = "d8a86c869af10f5435794de48becd39a34672c913f94bbfbffc331de69209278"
ORDER = ["old", "plain", "current"]


@lru_cache
def baseline(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != V2_HASH:
        raise ValueError("V2 source mismatch")
    spec = importlib.util.spec_from_file_location("frozen_v2", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def study(c):
    p = sim.plan_for(
        sim.Case(
            c.key, c.title, c.truth, c.difference, "", "", q=c.n, repeats=c.repeats, rate=bool(c.p)
        )
    )
    if not c.cap:
        return p, p
    enhanced = p.model_copy(deep=True)
    enhanced.design.runtime_bound = RuntimeBound(
        seconds=float(c.cap), evidence="Frozen generator support, 44 + 33 + 25 ≤ 120 s"
    )
    return p, enhanced


def fresh_draw(c, p, i):
    a, b, sa, sb, lost = arrays(c, i)
    profile = p.profiles[0]
    profile = (profile.provider, profile.id, profile.effort)
    rows = []
    for j in range(c.repeats):
        for ix, task in enumerate(p.task_ids):
            rows.append(
                engine.Trial(
                    task,
                    profile,
                    "A",
                    j + 1,
                    bool(a[ix, j]),
                    None if c.p else float(sa[ix, j]),
                    None if c.p else False,
                )
            )
            rows.append(
                engine.Trial(
                    task,
                    profile,
                    "B",
                    j + 1,
                    bool(b[ix, j]),
                    None if c.p else float(sb[ix, j]),
                    None if c.p else bool(lost[ix, j]),
                )
            )
    if c.p:
        return rows, [100 * (b.mean(1) - a.mean(1))]
    failures = -100 * lost.mean(1)
    return rows, [(sa - sb).mean(1), failures, failures]


def fresh_reference(c, x, version):
    """Direct tests at margins, independent of production confidence inversion."""
    if c.p:
        counts = tuple(sorted(Counter(x[0].tolist()).items()))

        def passes(bound, sign):
            return sim.stable(counts, bound, sign, 1, False, c.repeats == 1 and version != "old")

        if passes(10, 1):
            return "benefit"
        if passes(-10, -1):
            return "harm"
        return "equivalent" if passes(-10, 1) and passes(10, -1) else "uncertain"
    counts = tuple(sorted(Counter(x[1].tolist()).items()))
    if sim.stable(counts, -5, -1, 3, False):
        return "harm"
    if c.cap and version == "current":

        def beyond(bound, sign):
            fractions = np.array([0.05, 0.1, 0.2, 0.4, 0.6, 0.8, 0.95, 0.999])[:, None]
            logs = np.log1p(fractions * sign * (x[0] - bound) / (c.cap + sign * bound)).sum(1)
            return float(np.logaddexp.reduce(logs)) > math.log(120 * 8)
    else:
        center = x[0].mean()
        radius = t.ppf(1 - 0.05 / 6, c.n - 1) * x[0].std(ddof=1) / math.sqrt(c.n) + 7200 * (
            1 - 0.05 ** (1 / c.n)
        )

        def beyond(bound, sign):
            return sign * (center - bound) > radius

    if beyond(-15, -1):
        return "harm"
    if not sim.stable(counts, -5, 1, 3, False):
        return "uncertain"
    if beyond(15, 1):
        return "benefit"
    return "equivalent" if beyond(-15, 1) and beyond(15, -1) else "uncertain"


def evidence(r):
    m = r["profiles"][0]["metrics"][0]
    return {
        "result": r["verdict"],
        "reason": r["reason"],
        "effect": m["effect"],
        "interval": m["interval"],
        "method": m["method"],
    }


def run_one(arg):
    path, seed, draws, c, fresh = arg
    v2 = baseline(path)
    if fresh:
        p, p3 = study(c)
        truth = c.truth
    else:
        p = p3 = sim.plan_for(c)
        truth = c.target
    h = hashlib.sha256(p.model_dump_json(exclude={"design": {"runtime_bound"}}).encode())
    counts = {v: Counter() for v in ORDER}
    transitions = Counter()
    examples = {}
    for i in range(draws):
        rows, x = fresh_draw(c, p, i) if fresh else sim.draw(c, p, seed, i)[:2]
        h.update(repr([tuple(vars(r).values()) for r in rows]).encode())
        before = v2.analyze(p, rows, synthetic=True)
        plain = engine.analyze(p, rows, synthetic=True)
        after = plain if p is p3 else engine.analyze(p3, rows, synthetic=True)
        outputs = dict(zip(ORDER, (before, plain, after), strict=True))
        for version, r in outputs.items():
            if version == "current" and plain is after:
                counts[version][r["verdict"]] += 1
                continue
            reference = (
                fresh_reference(c, x, version)
                if fresh
                else sim.reference(c, x, v2=version == "old")
            )
            if r["verdict"] != reference or any(
                not math.isclose(m["effect"], float(values.mean()), abs_tol=1e-9)
                for m, values in zip(r["profiles"][0]["metrics"], x, strict=True)
            ):
                raise ValueError((version, c.key, i, reference, r["verdict"]))
            counts[version][r["verdict"]] += 1
        pair = before["verdict"] + "-" + after["verdict"]
        transitions[pair] += 1
        if pair not in examples:
            examples[pair] = {"index": i, **{k: evidence(v) for k, v in outputs.items()}}
    result = {
        "key": c.key,
        "title": c.title,
        "truth": truth,
        "n": len(p.task_ids),
        "draws": draws,
        "repeats": c.repeats,
        "inputs": h.hexdigest(),
        "rate": not p.sdd,
        "effects": ([c.difference] if c.p else [c.difference, -c.loss, -c.loss])
        if fresh
        else c.truth,
        "cap": c.cap if fresh else 0,
        "pairs": dict(transitions),
        "examples": examples,
    }
    for k, total in counts.items():
        correct, held = total[truth], total["uncertain"]
        wrong = draws - correct - held
        result[k] = {
            "correct": correct,
            "held": held,
            "wrong": wrong,
            "counts": dict(total),
            "upper": float(
                binomtest(wrong, draws, alternative="less")
                .proportion_ci(1 - 0.05 / len(FRESH))
                .high
            ),
        }
    return result


def run(path, fresh, workers):
    batches = (
        [(SEED, DRAWS, FRESH)] if fresh else [(sim.SEED, 2000, sim.CASES), (47931, 1000, sim.CASES)]
    )
    groups = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for seed, draws, cases in batches:
            jobs = [(path, seed, draws, c, fresh) for c in cases]
            rows = list(pool.map(run_one, jobs))
            if not fresh:
                old = sim.load_report(replication=seed == 47931)
                for a, b in zip(old["cases"], rows, strict=True):
                    if (
                        a["key"] != b["key"]
                        or a["inputs"] != b["inputs"]
                        or Counter(a["counts"]) != Counter(b["old"]["counts"])
                    ):
                        raise ValueError("Original data changed")
            groups.append({"seed": seed, "draws": draws, "cases": rows})
    result = {
        "schema": 3,
        "source": "fresh" if fresh else "development",
        "groups": groups,
        "engine": sim.fingerprint(),
        "previous": V2_HASH,
        "numpy": np.__version__,
        "python": platform.python_version(),
        "scipy": scipy.__version__,
        "generator": hashlib.sha256(
            Path(__file__).with_name("fresh_cases.py").read_bytes()
        ).hexdigest(),
        "runner": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    return {**result, "checksum": sim.digest(result)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v2", type=Path)
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--workers", default=5, type=int)
    args = parser.parse_args()
    print(
        json.dumps(
            run(args.v2, args.fresh, args.workers), indent=2, ensure_ascii=False, allow_nan=False
        )
    )
