import sys

from backtester.cli import main

# Always write UTF-8, so Polish text survives pipes and redirects on Windows, where Python
# otherwise uses the legacy code page (e.g. cp1250) for anything that is not a console.
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8")

# Worker processes of a search start by importing this module; they must not run the CLI.
if __name__ == "__main__":
    raise SystemExit(main())
