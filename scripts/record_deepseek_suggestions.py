"""Record real DeepSeek search proposals for the cases in tests/suggestion_cases.py.

Writes the full API response of each case to tests/fixtures/deepseek_suggest/<name>.json,
which the offline tests replay. Calls the paid API; needs DEEPSEEK_API_KEY.

    .venv\\Scripts\\python scripts/record_deepseek_suggestions.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts"))

from record_deepseek_answers import RecordingTransport  # noqa: E402
from suggestion_cases import CASES  # noqa: E402

from backtester.suggest import suggest  # noqa: E402
from backtester.translate import REQUEST_TIMEOUT_S  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "deepseek_suggest"


def main() -> int:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    failed = 0
    for case in CASES:
        transport = RecordingTransport()
        with httpx.Client(transport=transport, timeout=REQUEST_TIMEOUT_S) as client:
            suggestions = suggest(case.strategy, language=case.language, client=client)
        path = FIXTURES / f"{case.name}.json"
        path.write_text(json.dumps(transport.body, indent=2, ensure_ascii=False) + "\n", "utf-8")
        try:
            case.check(suggestions)
            status = "ok"
        except AssertionError as exc:
            failed += 1
            status = f"CHECK FAILED: {exc}"
        usage = transport.body.get("usage", {})
        print(
            f"{case.name}: {status} (tokens in {usage.get('prompt_tokens')}, "
            f"out {usage.get('completion_tokens')})"
        )
        for s in suggestions:
            print(f"  - {s.name}: {s.reason}")
            print(f"    {json.dumps(s.spec, ensure_ascii=False)}")
            for id_, reason in s.reasons.items():
                print(f"    {id_}: {reason}")
            for error in s.errors:
                print(f"    ERROR: {error}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
