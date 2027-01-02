"""The version is the same wherever it is written."""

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


def test_the_lock_file_has_the_version():
    with (ROOT / "uv.lock").open("rb") as handle:
        packages = tomllib.load(handle)["package"]
    (own,) = [package for package in packages if package["name"] == "adbwire"]
    assert own["version"] == adbwire.__version__


def test_the_changelog_and_the_install_command_name_a_release():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    releases = re.findall(r"^## \[(\d[^\]]*)\]", changelog, flags=re.MULTILINE)
    assert releases, "the changelog has no release"
    newest = releases[0]
    assert ".dev" not in newest
    commands = re.findall(r"^pip install .+$", readme, flags=re.MULTILINE)
    address = f"git+https://github.com/NekoBend/adbwire.git@v{newest}"
    assert commands == [f'pip install "{address}"']
    assert f"Without `@v{newest}`" in readme
    page = f"https://github.com/NekoBend/adbwire/releases/tag/v{newest}"
    lines = changelog.splitlines()
    assert lines.count("## [Unreleased]") == 1
    assert len(releases) == len(set(releases))
    links = re.findall(r"^\[([^\]]+)\]: ", changelog, flags=re.MULTILINE)
    assert links == ["Unreleased", *releases]
    assert f"[{newest}]: {page}" in lines
    since = f"https://github.com/NekoBend/adbwire/compare/v{newest}...main"
    assert f"[Unreleased]: {since}" in lines
    if ".dev" not in adbwire.__version__:
        assert newest == adbwire.__version__
