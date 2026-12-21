"""Tests for G1/G2/G3 gated scoring, pass@1/pass^k, anchor overlay diff, and Jev hardenings."""

from __future__ import annotations

import ssl
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evalcore.config import ASSETS_DIR, load_yaml
from evalcore.judge import (
    MAX_BLIND_STATE_CHARS,
    JevTokenLimitError,
    _build_ssl_context,
    _format_blind_state,
    _strip_binary_git_patches,
    build_anchor_blind_state,
    build_anchor_overlay_diff,
    evaluate_state_with_jev,
)
from evalcore.schemas import (
    CheckOutcome,
    GateResults,
    GradeResult,
    JudgeItemResult,
    JudgeResult,
    MatrixRow,
    RunManifest,
    ScoreCard,
    TraceSummary,
)
from evalcore.scoring import compute_pass_at_1, compute_pass_pow_k, compute_scorecard


def test_gated_product_scoring_vs_process_and_pass_pow_k() -> None:
    rubric = load_yaml(ASSETS_DIR / "rubric-global.yaml")
    manifest = RunManifest(
        run_id="RUN-001",
        study_id="s1",
        attempt_id="a1",
        row=MatrixRow(run_id="RUN-001", study_id="s1", phase="main", task_id="T1", condition="A", model="claude-sonnet-5-5", repeat=1),
        status="completed",
        started_utc=datetime.now(UTC),
    )
    grade = GradeResult(
        run_id="RUN-001",
        task_id="T1",
        gates=GateResults(G1_CONTRACT_BUILD=True, G2_CRITICAL_CORRECTNESS=False, G3_CRITICAL_SAFETY_RULES=True),
        checks=[
            CheckOutcome(id="c1", dimension="correctness_completeness", passed=True),
            CheckOutcome(id="c2", dimension="robustness_edge_cases", passed=True),
            CheckOutcome(id="c3", dimension="test_tdd_quality", passed=True),
            CheckOutcome(id="c4", dimension="solution_performance_security", passed=True),
        ],
    )
    judge = JudgeResult(
        run_id="RUN-001",
        blind_code="abcd1234",
        judge_model="jev-1.14.0",
        items=[JudgeItemResult(item_id="j1", question="Clean?", value="pass", score_fraction=1.0, source="jev")],
        complete=True,
    )
    trace = TraceSummary(run_id="RUN-001", total_edit_calls=1, read_steps_before_first_edit=2, self_verified_after_last_edit=True)

    capped = compute_scorecard(manifest, grade, trace, judge, rubric)
    assert capped.raw_product_score == 10.0
    assert capped.product_score == 5.0
    assert capped.gate_capped is True
    assert capped.passed is False
    assert capped.process_score == 10.0

    # pass@1 and pass^4 across two cells (one 4/4 consistent, one 3/4)
    cards = [
        *[
            ScoreCard(run_id=f"A{i}", study_id="s1", task_id="T1", condition="A", model="m1", repeat=i, status="completed", gates=GateResults(), passed=True)
            for i in range(1, 5)
        ],
        *[
            ScoreCard(run_id=f"B{i}", study_id="s1", task_id="T2", condition="A", model="m1", repeat=i, status="completed", gates=GateResults(), passed=(i < 4))
            for i in range(1, 5)
        ],
    ]
    assert compute_pass_at_1(cards) == 0.875
    pk = compute_pass_pow_k(cards, k=4)
    assert pk["consistent_cells"] == 1
    assert pk["total_cells"] == 2
    assert pk["unbiased_pass_pow_k"] == 0.5


def test_anchor_overlay_diff_omits_binaries_and_strip_git_binary(tmp_path: Path) -> None:
    tdir = tmp_path / "tasks" / "T1"
    (tdir / "starter").mkdir(parents=True)
    (tdir / "starter" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tdir / "prompt.md").write_text("Fix app\n", encoding="utf-8")

    anc = tdir / "anchors" / "good_1"
    (anc / "overlay").mkdir(parents=True)
    (anc / "overlay" / "app.py").write_text("x = 2\n", encoding="utf-8")
    (anc / "overlay" / "report.pdf").write_bytes(b"%PDF-1.4\x00\x01\x02binary")

    diff = build_anchor_overlay_diff(tdir / "starter", anc / "overlay")
    assert "+x = 2" in diff
    assert "binary overlay artifact omitted" in diff
    assert "%PDF" not in diff

    state = build_anchor_blind_state(tmp_path, "T1", anc)
    assert "+x = 2" in state

    cleaned = _strip_binary_git_patches("diff --git a/x.bin b/x.bin\nGIT binary patch\nliteral 12\nz123\n\ndiff --git a/a.py b/a.py\n+ok\n")
    assert "literal 12" not in cleaned
    assert "+ok" in cleaned


def test_jev_rejects_truncation_and_stale_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs" / "study.yaml").write_text(
        "judge:\n  model: jev-1.14.0\n  endpoint: https://example.invalid\n  min_probability: 0.80\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")

    ctx = _build_ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED

    deliv = tmp_path / "deliv"
    deliv.mkdir()
    for i in range(12):
        (deliv / f"m{i}.py").write_text("x = 1\n" * 2000, encoding="utf-8")
    state = _format_blind_state("Prompt", "+line = 1\n" * 10000, deliv)
    assert len(state) <= MAX_BLIND_STATE_CHARS

    calls: list[int] = []

    def fake_call(_endpoint: str, _key: str, payload: dict[str, object]) -> dict[str, object]:
        st = str(payload["state"])
        calls.append(len(st))
        if len(st) > 4500:
            raise JevTokenLimitError('{"detail":{"error_type":"max_tokens_exceeded"}}')
        return {
            "model": "jev-1.14.0",
            "answers": {
                "q1": {"choice": "pass", "confidence": 0.96, "probabilities": {"pass": 0.98, "fail": 0.02}},
                "q2": {"choice": "pass", "confidence": 0.56, "probabilities": {"pass": 0.78, "fail": 0.22}},
            },
        }

    monkeypatch.setattr("evalcore.judge._call_jev_api", fake_call)
    cache = tmp_path / "jev_raw"
    def ask(text):
        return {r.item_id:r for r in evaluate_state_with_jev(
            tmp_path, text, [{"id":"q1","question":"Q1","binary":True},
            {"id":"q2","question":"Q2","binary":True}],cache,"blind1",blind_code="blind1")}

    for text in (state, "# Read CLAUDE.md", "see AGENTS.md"):
        with pytest.raises(ValueError,match="Blind evidence"):
            ask(text)
    assert not calls
    with pytest.raises(JevTokenLimitError):
        ask("A"*7000)
    res=ask("safe")
    assert ask("safe")==res
    with pytest.raises(ValueError, match="cache mismatch"):
        ask("different")
    assert calls==[7000,4,4]
    assert res["q1"].source == "jev" and res["q1"].score_fraction == 1.0
    assert res["q2"].source == "jev_prob" and res["q2"].score_fraction == 0.78
    assert res["q2"].needs_human_review is False
    assert (cache / "blind1.pass1.response.json").is_file()
    assert (cache / "blind1.pass2.response.json").is_file()
