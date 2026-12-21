"""Synthetic archive pairing checks."""

import pytest

from evalcore import retrospective as retro


def test_missing_repeats_are_neither_wins_nor_losses():
    rows = [
        {
            "provider": "claude",
            "model": "test",
            "effort": "medium",
            "task_id": t,
            "condition": c,
            "repeat": r,
            "passed": c == "B",
            "status": "completed",
            "execution_mode": "single_turn",
        }
        for t in ("T1", "T2")
        for c in ("A", "B")
        for r in range(1, 5)
    ]
    rows[-1]["status"] = "infra_error"
    result = retro.compare(rows, "A", "B")
    assert result["matched"] == ["0/4", "4/4"]
    assert result["skipped"] == [["test", "T2", 4, 3]]
    assert result["profiles"][0]["effect"] == 100
    assert result["profiles"][0]["verdict"] == "uncertain"
    with pytest.raises(ValueError, match="Bad repeat"):
        retro.compare(rows + [rows[0]], "A", "B")
    with pytest.raises(ValueError, match="No common"):
        retro.compare(rows[8:], "A", "B")
    with pytest.raises(ValueError, match="No common"):
        retro.compare(
            [dict(r, effort="high") if r["condition"] == "B" else r for r in rows], "A", "B"
        )


def test_archive_profiles_use_their_own_complete_tasks():
    rows = [
        {
            "provider": "claude",
            "model": model,
            "effort": "medium",
            "task_id": task,
            "condition": arm,
            "repeat": repeat,
            "passed": (arm == "B") == (model == "first"),
            "status": "completed",
            "execution_mode": "single_turn",
        }
        for model in ("first", "second")
        for task in ("one", "two")
        for arm in ("A", "B")
        for repeat in range(1, 5)
    ]
    rows[-1]["status"] = "infra_error"
    result = retro.compare(rows, "A", "B")
    assert result["matched"] == ["4/12", "8/12"]
    assert result["skipped"] == [["second", "two", 4, 3]]
    assert sorted(p["effect"] for p in result["profiles"]) == [-100, 100]
    assert all(p["verdict"] == "uncertain" for p in result["profiles"])
