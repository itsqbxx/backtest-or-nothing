"""Shared pytest setup: ``llm`` tests call the paid DeepSeek API and run only with --run-llm."""

from __future__ import annotations

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-llm",
        action="store_true",
        help="run the tests marked llm (real DeepSeek API, needs DEEPSEEK_API_KEY, costs money)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-llm"):
        return
    skip = pytest.mark.skip(reason="calls the paid DeepSeek API; run with --run-llm")
    for item in items:
        if "llm" in item.keywords:
            item.add_marker(skip)
