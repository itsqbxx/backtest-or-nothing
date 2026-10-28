"""The Docker image installs pinned versions; every runtime dependency must have a pin."""

import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _name(requirement: str) -> str:
    return re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def test_every_runtime_dependency_is_pinned_for_the_image():
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pins = {}
    for line in (REPO_ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            assert "==" in line, f"not an exact pin: {line}"
            pins[_name(line)] = line
    missing = [dep for dep in project["project"]["dependencies"] if _name(dep) not in pins]
    assert missing == []


def test_docker_build_context_leaves_out_secrets_and_data():
    ignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "*" in ignore  # everything is excluded unless listed
    allowed = [line for line in ignore if line.startswith("!")]
    assert not any(name in line for line in allowed for name in (".env", "data", "tests"))
