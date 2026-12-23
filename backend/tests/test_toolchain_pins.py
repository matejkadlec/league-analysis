"""The toolchain pin check fails when one file is bumped without its peers.

Each case bumps one pin in a copy of the real files, as Dependabot does, and
expects the check to name that file with both versions.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from script_sandbox import REPO_ROOT

CHECK = "tools/check-toolchain-pins.sh"
PINNED_FILES = (
    ".nvmrc",
    ".python-version",
    "README.md",
    "backend/Dockerfile",
    "backend/pyproject.toml",
    "compose.gate.yml",
    "compose.production.yml",
    "frontend/Dockerfile",
    "frontend/package.json",
    "gate.Dockerfile",
)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    for relative in (CHECK, *PINNED_FILES):
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / relative, tmp_path / relative)
    return tmp_path


def _check(checkout: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", CHECK],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def _bump(checkout: Path, file: str, pin: str, version: str) -> str:
    """Replace the version `pin` captures, and return the one it replaced."""
    path = checkout / file
    source = path.read_text()
    match = re.search(pin, source)
    assert match is not None, f"{file} has no pin matching {pin}"
    path.write_text(source[: match.start(1)] + version + source[match.end(1) :])
    return match.group(1)


def test_the_repository_pins_agree(checkout: Path) -> None:
    result = _check(checkout)

    assert result.returncode == 0, result.stderr


def test_a_playwright_bump_without_the_gate_browser_is_refused(checkout: Path) -> None:
    """Dependabot cannot reach the install line, only the package pin."""
    previous = _bump(
        checkout, "frontend/package.json", r'"@playwright/test": "([^"]+)"', "99.0.0"
    )

    result = _check(checkout)

    assert result.returncode == 1
    assert (
        f"Playwright: gate.Dockerfile names {previous}, expected 99.0.0"
        in result.stderr
    )


def test_a_removed_playwright_install_is_refused(checkout: Path) -> None:
    """A reworded install line must not turn the comparison into a pass."""
    _bump(checkout, "gate.Dockerfile", r"(playwright@\S+ install)", "true")

    result = _check(checkout)

    assert result.returncode == 1
    assert "Playwright: gate.Dockerfile names nothing" in result.stderr


@pytest.mark.parametrize(
    ("file", "pin", "bumped"),
    [
        pytest.param(
            "backend/pyproject.toml",
            r'requires-python = "([^"]+)"',
            ">=3.98,<3.99",
            id="requires-python",
        ),
        pytest.param(
            "gate.Dockerfile", r"uv venv --python (\S+)", "3.98", id="gate-pre-commit"
        ),
    ],
)
def test_a_python_minor_that_leaves_the_pinned_one_is_refused(
    checkout: Path, file: str, pin: str, bumped: str
) -> None:
    previous = _bump(checkout, file, pin, bumped)

    result = _check(checkout)

    assert result.returncode == 1
    assert f"names {bumped}, expected {previous}" in result.stderr
    assert file in result.stderr


def test_a_python_bump_names_every_file_left_on_the_old_minor(checkout: Path) -> None:
    (checkout / ".python-version").write_text("3.98.0\n")

    result = _check(checkout)

    assert result.returncode == 1
    assert "backend/pyproject.toml requires-python names" in result.stderr
    assert "expected >=3.98,<3.99" in result.stderr
    assert "gate.Dockerfile names" in result.stderr
    assert "backend/Dockerfile names" in result.stderr
