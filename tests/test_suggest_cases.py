"""Suggestion cases from suggestion_cases.py: on recorded answers, and on the real API (llm)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from suggestion_cases import CASES, Case

from backtester.suggest import suggest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "deepseek_suggest"


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_recorded_answer(case: Case):
    body = json.loads((FIXTURES / f"{case.name}.json").read_text(encoding="utf-8"))
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body)))
    case.check(suggest(case.strategy, language=case.language, api_key="test-key", client=client))


@pytest.mark.llm
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_real_api(case: Case):
    case.check(suggest(case.strategy, language=case.language))
