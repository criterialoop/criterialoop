"""Checks independent of the verdict labels and reference calculation in simulation.py."""

import json
import math
from importlib.util import find_spec

import pytest

from evalcore import simulation as sim
from evalcore.studio import Studio

stats = pytest.mark.skipif(find_spec("scipy") is None, reason="install the design extra")
CASES = {c.key: c for c in sim.CASES}


def test_studio_report_integrity_and_no_study_needed(tmp_path, monkeypatch):
    studio = Studio(tmp_path / "studies")
    result = studio.request({"op": "simulation"})
    assert result["source"] == "synthetic" and not studio.roots
    assert result["draws"] == 2000 and len(result["cases"]) == 20
    second = studio.request({"op": "simulation", "replication": True})
    assert second["seed"] != result["seed"] and second["draws"] == 1000
    assert second["engine"] == result["engine"]
    download = studio.request({"op": "simulation", "replication": True, "download": True})
    assert download["text"] == sim.BUNDLE.with_name("simulation-check.json").read_text()
    path = tmp_path / "copy.json"
    monkeypatch.setattr(sim, "BUNDLE", path)
    path.write_text(json.dumps(result))
    assert sim.load_report() == result
    result["cases"][0]["wrong"] += 1
    path.write_text(json.dumps(result))
    with pytest.raises(ValueError, match="eşleşmiyor"):
        studio.request({"op": "simulation"})
    result.pop("checksum")
    result["engine"] = "stale"
    path.write_text(json.dumps({**result, "checksum": sim.digest(result)}))
    with pytest.raises(ValueError, match="eşleşmiyor"):
        sim.load_report()


def test_known_truth_and_error_accounting():
    result = sim.load_report()
    for c in result["cases"]:
        gain = c["truth"][0]
        limit = 10 if c["rate"] else 15
        if c["loss"] > 5 or gain < -limit:
            truth = "harm"
        elif c["loss"] == 5 or abs(gain) == limit:
            truth = "boundary"
        elif gain > limit:
            truth = "benefit"
        else:
            truth = "equivalent"
        assert c["target"] == truth
        assert sum(c["counts"].values()) == result["draws"]
        assert c["wrong"] == result["draws"] - c["counts"]["uncertain"] - c["counts"].get(truth, 0)
        assert c["wrong"] <= c["missed"] <= c["tested"] <= result["draws"]
        lo, hi = c["interval"]
        assert 0 <= lo <= c["wrong"] / result["draws"] <= hi <= 1 and hi > lo
        assert set(c["examples"]) == {k for k, v in c["counts"].items() if v}


def test_analytic_tail_probability_and_paired_controls():
    report = sim.load_report()
    cases = {r["key"]: r for r in report["cases"]}
    for key in ("rare", "rare-more", "rare-reverse", "rare-equal"):
        r = cases[key]
        probability = 0.99 ** r["q"]
        n = report["draws"]
        assert abs(r["absent"] - probability * n) < 5 * math.sqrt(
            n * probability * (1 - probability)
        )
        assert r["previous"]["wrong"] == r["previous"]["wrong_absent"] == r["absent"]
        assert r["wrong"] == r["wrong_absent"] == 0
        assert r["counts"]["uncertain"] == n
    assert cases["copies"]["previous"]["wrong"] > 0
    assert cases["copies"]["counts"]["uncertain"] == report["draws"]
    assert cases["declared"]["counts"]["uncertain"] == report["draws"]
    assert cases["small"]["counts"]["uncertain"] == report["draws"]
    assert cases["rate"]["counts"]["uncertain"] > cases["repeat"]["counts"]["uncertain"]
    assert (
        cases["rare-more"]["previous"]["counts"]["uncertain"]
        > cases["rare"]["previous"]["counts"]["uncertain"]
    )


@stats
def test_fixed_seed_reproduction_and_shared_draws():
    def rows(k, seed=sim.SEED):
        c = CASES[k]
        return sim.draw(c, sim.plan_for(c), seed, 10)[0]

    assert rows("copies") == rows("declared")
    assert rows("rare") == rows("rare-more")[:320]
    assert rows("rate") == rows("repeat")[:320]
    assert rows("rate") != rows("rate", 214)
    assert sim.simulate(CASES["gain"], 5, 11) == sim.simulate(CASES["gain"], 5, 11)


@stats
@pytest.mark.parametrize("replication", [True, False])
def test_every_displayed_example_replays_and_t_interval_matches_scipy(replication, monkeypatch):
    # Replay the archived V2 rate grid. The V3 suite has its own replay below.
    monkeypatch.setattr(sim.reliability, "SINGLE_PAIR", sim.reliability.FRACTIONS)
    from scipy.stats import ttest_1samp

    report = sim.load_report(replication=replication)
    for entry in report["cases"]:
        c = CASES[entry["key"]]
        p = sim.plan_for(c)
        for verdict, ex in entry["examples"].items():
            rows, data, events = sim.draw(c, p, report["seed"], ex["index"])
            actual = sim.reliability.analyze(p, rows, synthetic=True)
            assert sim.reference(c, data, v2=True) == verdict == actual["verdict"]
            assert events == ex["events"]
            assert sim.DECISIONS[int(entry["codes"][ex["index"]])] == sim.reference(
                c, data, legacy=True
            )
            metrics = actual["profiles"][0]["metrics"]
            for m, saved in zip(metrics, ex["metrics"], strict=True):
                assert m["effect"] == pytest.approx(saved["effect"])
                assert m["interval"] == pytest.approx(saved["interval"])
            if not c.rate and c.copies == 1:
                test = ttest_1samp(data[0], 0)
                assert metrics[0]["interval"] == pytest.approx(
                    test.confidence_interval(1 - 0.05 / 3)
                )
                assert metrics[0]["p_adjusted"] == pytest.approx(min(1, 3 * test.pvalue))


@stats
def test_independent_check_rejects_corrupt_decisions(monkeypatch):
    analyze = sim.reliability.analyze

    def changed(*args, **kwargs):
        result = analyze(*args, **kwargs)
        result["verdict"] = "harm" if result["verdict"] != "harm" else "benefit"
        return result

    monkeypatch.setattr(sim.reliability, "analyze", changed)
    with pytest.raises(ValueError, match="Reference mismatch"):
        sim.simulate(CASES["gain"], 1, 17)


@stats
def test_exact_binomial_calibration_at_bounded_null():
    # Enumeration over independent ±100 outcomes, mean 10, strict 10-point margin.
    # This sums the exact sampling mass of all wrong definitive verdicts.
    c = CASES["boundary-rate"]
    p = sim.plan_for(c)
    template = sim.draw(c, p, 12, 0)[0]
    from dataclasses import replace

    error = 0
    for k in range(c.q + 1):
        rows = [replace(r, success=(i // 2 < k) == (r.arm == "B")) for i, r in enumerate(template)]
        verdict = sim.reliability.analyze(p, rows, synthetic=True)["verdict"]
        if verdict != "uncertain":
            error += math.comb(c.q, k) * 0.55**k * 0.45 ** (c.q - k)
    assert 0 < error <= 0.05


@pytest.mark.parametrize("replication", [True, False])
def test_paired_baseline_transition_matrix(replication):
    from collections import Counter

    report = sim.load_report(replication=replication)
    old, inputs = sim.baseline(replication)
    assert report["baseline"] == old["engine"] != report["engine"]
    for c in report["cases"]:
        assert c["inputs"] == inputs[c["key"]]["inputs"]
        assert c["codes"] == inputs[c["key"]]["codes"]
        previous, current = Counter(), Counter()
        for pair, number in c["transitions"].items():
            before, after = pair.split("-")
            assert before == after or after == "uncertain"
            previous[before] += number
            current[after] += number
        assert previous == Counter(c["previous"]["counts"])
        assert current == Counter(c["counts"])
        assert len(c["codes"]) == report["draws"]
        assert previous == Counter(sim.DECISIONS[int(code)] for code in c["codes"])
    report["cases"][0]["inputs"] = "broken"
    with pytest.raises(ValueError, match="eşleştirmesi"):
        sim.verify_pair(report, replication)


@stats
def test_every_changed_decision_example_replays(monkeypatch):
    monkeypatch.setattr(sim.reliability, "SINGLE_PAIR", sim.reliability.FRACTIONS)
    for flag in (True, False):
        report = sim.load_report(replication=flag)
        for case in report["cases"]:
            c = CASES[case["key"]]
            p = sim.plan_for(c)
            for before, change in case["changes"].items():
                rows, data, _ = sim.draw(c, p, report["seed"], change["index"])
                assert sim.reference(c, data, legacy=True) == before
                actual = sim.reliability.analyze(p, rows, synthetic=True)
                assert actual["verdict"] == change["after"] == sim.reference(c, data, v2=True)
                assert actual["reason"] == change["reason"]


def test_retained_claims_and_lost_power_are_visible():
    cases = {c["key"]: c for c in sim.load_report()["cases"]}
    assert cases["loss"]["counts"]["harm"] > 1800
    assert cases["gain"]["previous"]["counts"]["benefit"] == 2000
    assert cases["gain"]["counts"]["uncertain"] == 2000
    assert cases["boundary-rate"]["wrong"] > 0
    assert cases["repeat"]["counts"]["benefit"] > 1800
