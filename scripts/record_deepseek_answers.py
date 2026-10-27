"""Record real DeepSeek answers for the cases in tests/translation_cases.py.

Writes the full API response of each case to tests/fixtures/deepseek/<name>.json, which the
offline tests replay. Calls the paid API; needs DEEPSEEK_API_KEY.

    .venv\\Scripts\\python scripts/record_deepseek_answers.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from translation_cases import CASES  # noqa: E402

from backtester.translate import REQUEST_TIMEOUT_S, translate  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "deepseek"


class RecordingTransport(httpx.HTTPTransport):
    """Keeps the body of the last response."""

    body: dict | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        response.read()
        self.body = response.json()
        return response


def main() -> int:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    failed = 0
    for case in CASES:
        transport = RecordingTransport()
        with httpx.Client(transport=transport, timeout=REQUEST_TIMEOUT_S) as client:
            result = translate(case.text, client=client)
        path = FIXTURES / f"{case.name}.json"
        path.write_text(json.dumps(transport.body, indent=2, ensure_ascii=False) + "\n", "utf-8")
        try:
            case.check(result)
            status = "ok"
        except AssertionError as exc:
            failed += 1
            status = f"CHECK FAILED: {exc}"
        print(f"{case.name}: {status}")
        print(f"  {json.dumps(result.draft, ensure_ascii=False)}")
        print(f"  missing={list(result.missing)}")
        print(f"  assumptions={list(result.assumptions)}")
        print(f"  unsupported={list(result.unsupported)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
