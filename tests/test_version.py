"""The version is written in pyproject.toml, the package and the README."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import adbwire

ROOT = Path(__file__).resolve().parent.parent


def _pyproject() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)


def test_the_package_version_matches_pyproject():
    assert adbwire.__version__ == _pyproject()["project"]["version"]


def test_the_package_tested_is_the_package_built():
    built = _pyproject()["tool"]["uv"]["build-backend"]["module-name"]
    assert built == adbwire.__name__


def test_no_program_is_installed():
    assert "scripts" not in _pyproject()["project"]
    assert "gui-scripts" not in _pyproject()["project"]


def test_the_readme_names_the_version():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    named = re.findall(r"\bversion (\d[0-9A-Za-z.+]*[0-9A-Za-z])", readme)
    assert named
    assert set(named) == {adbwire.__version__}
