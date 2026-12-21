"""Paired release evidence and the prospective acceptance criteria."""

import hashlib
import json
import math
from importlib.util import find_spec
from pathlib import Path

import pytest

from evalcore import simulation as sim
from evalcore import validation
from evalcore.studio import Studio

stats = pytest.mark.skipif(find_spec("scipy") is None, reason="install the design extra")


def test_studio_and_provenance(tmp_path):
    a = Studio(tmp_path / "studies")
    report = a.request({"op": "validation"})
    assert not a.roots
    for name, filename in (("generator", "fresh_cases.py"), ("runner", "compare_engines.py")):
        assert (
            report["fresh"][name]
            == hashlib.sha256(
                (Path(__file__).parents[1] / "scripts" / filename).read_bytes()
            ).hexdigest()
        )
    assert report["totals"]["fresh"]["n"] == 16000
    assert report["totals"]["development"]["n"] == 60000
    assert report["passed"] == all(report["checks"].values())
    for flag, g in zip((False, True), report["development"]["groups"], strict=True):
        historical = sim.load_report(replication=flag)
        for c, b in zip(g["cases"], historical["cases"], strict=True):
            assert c["inputs"] == b["inputs"]
            assert c["old"]["wrong"] == b["wrong"]
            assert c["current"] == c["plain"]


def test_tamper_rejected(tmp_path, monkeypatch):
    data = validation.read_set("fresh")
    monkeypatch.setattr(validation, "ROOT", tmp_path)
    a = data["groups"][0]["cases"][0]
    a["current"]["correct"] += 1
    with pytest.raises(ValueError):
        validation.verify_case(a, 1000)
    data.pop("checksum")
    data["checksum"] = sim.digest(data)
    (tmp_path / "validation-fresh.json").write_text(json.dumps(data))
    with pytest.raises(ValueError):
        validation.dashboard()


@stats
def test_predefined_acceptance_math():
    from scipy.stats import beta

    report = validation.dashboard()
    r = report["totals"]["fresh"]
    assert report["lower"] == pytest.approx(
        (r["current"]["correct"] - r["old"]["correct"]) / 16000 - math.sqrt(math.log(20) / 8000)
    )
    for c in report["fresh"]["groups"][0]["cases"]:
        for v in validation.VERSIONS:
            w = c[v]["wrong"]
            assert c[v]["upper"] == pytest.approx(beta.ppf(1 - 0.05 / 16, w + 1, 1000 - w))
    assert report["upper"] == max(
        c["current"]["upper"] for c in report["fresh"]["groups"][0]["cases"]
    )
    assert report["checks"]["upper"] == (report["upper"] < 0.02)
    assert r["current"]["correct"] - r["plain"]["correct"] == 3000
    assert r["plain"]["correct"] > r["old"]["correct"]
    assert r["current"]["wrong"] == r["old"]["wrong"] == 1
    d = report["totals"]["development"]
    assert d["current"]["wrong"] == 8 and d["old"]["wrong"] == 4


@stats
def test_replay_all_new_examples_and_independent_population_truth(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import compare_engines as audit

    report = validation.dashboard()
    for c, case in zip(audit.FRESH, report["fresh"]["groups"][0]["cases"], strict=True):
        assert case["key"] == c.key
        if c.p:
            assert 0 <= c.p + c.difference <= 100
        if c.cap:
            assert (
                c.shock == 0 and 44 + max(abs(c.difference - 10), abs(c.difference + 25)) <= c.cap
            )
        threshold = 10 if c.p else 15
        if c.loss > 5 or c.difference < -threshold:
            expected = "harm"
        elif abs(c.difference) == threshold or c.loss == 5:
            expected = "boundary"
        else:
            expected = "benefit" if c.difference > threshold else "equivalent"
        assert expected == case["truth"]
        p, p3 = audit.study(c)
        for ex in case["examples"].values():
            rows, x = audit.fresh_draw(c, p, ex["index"])
            for version in validation.VERSIONS:
                assert ex[version]["result"] == audit.fresh_reference(c, x, version)
                if version == "old":
                    continue
                current = sim.reliability.analyze(
                    p3 if version == "current" else p, rows, synthetic=True
                )
                saved = ex[version]
                assert saved["result"] == current["verdict"]
                m = current["profiles"][0]["metrics"][0]
                assert saved["interval"] == pytest.approx(m["interval"])
                assert saved["effect"] == pytest.approx(m["effect"])
                assert saved["reason"] == current["reason"]
