"""Read-only comparison of frozen development and prospective evidence."""

import json
import math
from collections import Counter
from pathlib import Path

from evalcore.approval import require
from evalcore.simulation import digest, fingerprint

ROOT = Path(__file__).parent / "assets"
PINS = {
    "fresh": "273bac18f2b2442269f610ee4da4c84f2377d25c88eb1096eedf908ea56f6c15",
    "development": "ce55994ac2b0704cdf7fa60b2d067514b097a9053fdb4c09a43c354cb59bc502",
}
VERSIONS = ("old", "plain", "current")
ERROR = "Karşılaştırma kanıtı eşleşmiyor. Sürümü ve girdileri incele."


def verify_case(c, n):
    a, b = Counter(), Counter()
    for pair, k in c["pairs"].items():
        left, right = pair.split("-")
        a[left] += k
        b[right] += k
        ex = c["examples"][pair]
        require(
            0 <= ex["index"] < n
            and ex["old"]["result"] == left
            and ex["current"]["result"] == right,
            ERROR,
        )
    require(
        c["draws"] == n
        and a == Counter(c["old"]["counts"])
        and b == Counter(c["current"]["counts"]),
        ERROR,
    )
    for version in VERSIONS:
        z = c[version]
        require(
            sum(z["counts"].values()) == n
            and z["correct"] == z["counts"].get(c["truth"], 0)
            and z["held"] == z["counts"].get("uncertain", 0)
            and z["correct"] + z["wrong"] + z["held"] == n,
            ERROR,
        )
    require(c["cap"] or c["current"] == c["plain"], ERROR)


def read_set(name):
    data = json.loads((ROOT / f"validation-{name}.json").read_text())
    checksum = data.pop("checksum")
    require(
        data["source"] == name
        and data["engine"] == fingerprint()
        and checksum == PINS[name] == digest(data),
        ERROR,
    )
    expected = (
        [(37190413, 1000, 16)] if name == "fresh" else [(20261217, 2000, 20), (47931, 1000, 20)]
    )
    require([(g["seed"], g["draws"], len(g["cases"])) for g in data["groups"]] == expected, ERROR)
    for group in data["groups"]:
        for case in group["cases"]:
            verify_case(case, group["draws"])
    data["checksum"] = checksum
    return data


def summary(cases):
    n = sum(c["draws"] for c in cases)
    scores = {}
    for version in VERSIONS:
        totals = {key: sum(c[version][key] for c in cases) for key in ("correct", "wrong", "held")}
        called = n - totals["held"]
        scores[version] = {**totals, "conditional": totals["wrong"] / called if called else None}
    gained = lost = 0
    for c in cases:
        for pair, freq in c["pairs"].items():
            a, b = pair.split("-")
            gained += freq * (a != c["truth"] == b)
            lost += freq * (a == c["truth"] != b)
    require(gained - lost == scores["current"]["correct"] - scores["old"]["correct"], ERROR)
    return {"n": n, "gained": gained, "lost": lost, **scores}


def dashboard():
    fresh = read_set("fresh")
    dev = read_set("development")
    require(
        all(
            fresh[k] == dev[k]
            for k in ("engine", "previous", "runner", "generator", "numpy", "python", "scipy")
        ),
        ERROR,
    )
    populations = fresh["groups"][0]["cases"]
    seen = [c for batch in dev["groups"] for c in batch["cases"]]
    s = summary(populations)
    d = summary(seen)
    lower = (s["gained"] - s["lost"]) / s["n"] - math.sqrt(2 * math.log(20) / s["n"])
    upper = max(c["current"]["upper"] for c in populations)
    checks = {
        "gain": all(x["current"]["correct"] > x["old"]["correct"] for x in (d, s)),
        "plain": all(x["plain"]["correct"] > x["old"]["correct"] for x in (d, s)),
        "lower": lower > 0,
        "observed": all(100 * c["current"]["wrong"] <= c["draws"] for c in populations + seen),
        "upper": upper < 0.02,
    }
    return {
        "fresh": fresh,
        "development": dev,
        "totals": {"fresh": s, "development": d},
        "lower": lower,
        "upper": upper,
        "checks": checks,
        "passed": all(checks.values()),
    }
