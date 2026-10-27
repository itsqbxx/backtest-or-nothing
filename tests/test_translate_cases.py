"""Translation cases from translation_cases.py: on recorded answers, and on the real API (llm)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from translation_cases import CASES, Case

from backtester.translate import translate

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "deepseek"


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_recorded_answer(case: Case):
    body = json.loads((FIXTURES / f"{case.name}.json").read_text(encoding="utf-8"))
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body)))
    case.check(translate(case.text, api_key="test-key", client=client))


@pytest.mark.llm
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_real_api(case: Case):
    case.check(translate(case.text))
