"""Standalone simulation scenario suite (runnable without pytest too)."""
from __future__ import annotations

import asyncio

import pytest

from app.simulator.scenarios import SCENARIOS, run_all_scenarios


@pytest.mark.parametrize("scenario_fn", SCENARIOS,
                         ids=[fn.__name__ for fn in SCENARIOS])
async def test_scenario(scenario_fn):
    result = await scenario_fn()
    assert result["passed"], f"{result['name']}: {result['details']}"


async def test_full_suite_summary():
    summary = await run_all_scenarios()
    assert summary["total"] == 11
    assert summary["passed"] == 11, [
        r for r in summary["results"] if not r["passed"]]
