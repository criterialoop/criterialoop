"""Run against the frozen 28881f6 source tree only. See docs/simulation.md."""

import hashlib
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from evalcore import simulation as sim


def replay(args):
    c, seed, draws = args
    p = sim.plan_for(c)
    h = hashlib.sha256(p.model_dump_json().encode())
    decisions = []
    for i in range(draws):
        rows, data, _ = sim.draw(c, p, seed, i)
        h.update(repr([tuple(vars(r).values()) for r in rows]).encode())
        v = sim.reliability.analyze(p, rows, synthetic=True)["verdict"]
        if v != sim.reference(c, data):
            raise ValueError((c.key, seed, i))
        decisions.append(v)
    return {
        "inputs": h.hexdigest(),
        "codes": "".join(str(sim.DECISIONS.index(v)) for v in decisions),
    }


def run():
    if sim.fingerprint() != "06ae01ae3cf3d966c97313634c27a669ed66d03d5a0b84716382cdaa5b12bc6b":
        raise ValueError("Point PYTHONPATH to src in the 28881f6 archive")
    output = {}
    with ProcessPoolExecutor(max_workers=5) as pool:
        for check in (False, True):
            report = sim.load_report(replication=check)
            jobs = [(case, report["seed"], report["draws"]) for case in sim.CASES]
            results = {}
            for c, r in zip(report["cases"], pool.map(replay, jobs), strict=True):
                counts = Counter(sim.DECISIONS[int(k)] for k in r["codes"])
                if counts != Counter(c["counts"]):
                    raise ValueError(c["key"])
                results[c["key"]] = r
            output[str(report["seed"])] = {"original": report["checksum"], "cases": results}
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    run()
