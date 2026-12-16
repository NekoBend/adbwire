"""What adbwire may import: the standard library and adbwire, nothing else.

adbwire is the bottom of the tools built on it, so it must not import any of
them, nor any other package. Every import counts: at run time, inside a
function, and for type checking only; relative imports are resolved first.
Every module under src/adbwire is listed in `MODULES`, so a new module has to
be added there, and each one is imported afresh while the tools built on
adbwire cannot be imported at all.
"""

from __future__ import annotations

import ast
import importlib
import sys
from importlib.util import resolve_name
from pathlib import Path

import pytest

import adbwire

SOURCE_DIR = Path(adbwire.__file__).parent
SRC_DIR = SOURCE_DIR.parent

MODULES = (
    "adbwire",  # the package itself
    "adbwire._json",
    "adbwire.adb",
    "adbwire.errors",
    "adbwire.failure",
    "adbwire.packagename",
    "adbwire.pin",
    "adbwire.select",
    "adbwire.state",
)
# The tools built on adbwire. They may import adbwire; it must never import
# them, and its modules import while none of them can be imported.
TOOLS = frozenset({"adbguest", "uiprobe", "stateset", "uidrive", "uicrawl"})


def module_name(path: Path) -> str:
    """Return the importable name of `path` ("adbwire.pin", "adbwire")."""
    parts = list(path.relative_to(SRC_DIR).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def imported_names(source: str, name: str, *, package: bool) -> set[str]:
    """Return every absolute module name that `source` (module `name`) imports.

    Relative imports are resolved; ``from a import b`` counts both ``a`` and
    ``a.b``, since ``b`` may be a module.
    """
    anchor = name if package else name.rpartition(".")[0]
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        targets: list[str] = []
        if isinstance(node, ast.Import):
            targets = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = resolve_name("." * node.level + base, anchor)
            targets = [base, *(f"{base}.{alias.name}" for alias in node.names)]
        for target in targets:
            # ``adbwire.x.__init__`` is the package ``adbwire.x`` itself.
            while target.endswith(".__init__"):
                target = target.removesuffix(".__init__")
            found.add(target)
    return found


def foreign_imports(source: str, name: str, *, package: bool) -> list[str]:
    """Return every import in `source` of neither adbwire nor the standard library."""
    return sorted(
        target
        for target in imported_names(source, name, package=package)
        if target.split(".")[0] != "adbwire"
        and target.split(".")[0] not in sys.stdlib_module_names
    )


def sources() -> list[Path]:
    return sorted(SOURCE_DIR.rglob("*.py"))


def test_every_module_is_listed() -> None:
    names = {module_name(path) for path in sources()}
    assert names == set(MODULES), (
        f"missing: {sorted(names - set(MODULES))}, gone: {sorted(set(MODULES) - names)}"
    )


def test_adbwire_imports_only_itself_and_the_standard_library() -> None:
    bad = {}
    for path in sources():
        name = module_name(path)
        found = foreign_imports(
            path.read_text(encoding="utf-8"), name, package=path.name == "__init__.py"
        )
        if found:
            bad[name] = found
    assert bad == {}


@pytest.mark.parametrize(
    "source",
    [
        "import uiprobe",
        "import uiprobe.errors",
        "from uiprobe import errors",
        "from uiprobe.errors import UiprobeError",
        "from stateset.apps import _AppsMixin",
        "import adbguest.clipjar",
        "def f():\n    import uidrive.input",
        "if TYPE_CHECKING:\n    from uicrawl.crawl import Policy",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import requests",
        "import adbwirex",
    ],
)
def test_the_checker_finds_each_kind_of_foreign_import(source: str) -> None:
    assert foreign_imports(source, "adbwire.pin", package=False), source


def test_the_checker_resolves_imports_from_the_package_itself() -> None:
    # The same rule holds for the package's own __init__.
    assert foreign_imports("from uiprobe import x", "adbwire", package=True)
    assert not foreign_imports("from . import errors", "adbwire", package=True)
    # ``from .. import x`` in the package leaves adbwire.
    with pytest.raises(ImportError):
        foreign_imports("from .. import x", "adbwire", package=True)


@pytest.mark.parametrize(
    "source",
    [
        "from adbwire.errors import AdbwireError",
        "from . import errors",
        "from .adb import AdbClient",
        "import adbwire.pin",
        "import os",
        "from collections.abc import Mapping",
        "from __future__ import annotations",
    ],
)
def test_the_checker_lets_adbwire_and_the_standard_library_pass(source: str) -> None:
    assert not foreign_imports(source, "adbwire.pin", package=False), source


def test_adbwire_modules_import_without_the_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Import every adbwire module afresh while no tool built on it can be
    # imported at all (a None entry in sys.modules makes its import fail); the
    # original modules come back when the test ends.
    before = set(sys.modules)
    for name in [n for n in sys.modules if n.split(".")[0] in TOOLS | {"adbwire"}]:
        if name.split(".")[0] == "adbwire":
            monkeypatch.delitem(sys.modules, name)
        else:
            monkeypatch.setitem(sys.modules, name, None)
    for tool in TOOLS:
        monkeypatch.setitem(sys.modules, tool, None)
    for name in MODULES:
        importlib.import_module(name)
    # No tool was loaded by that, and every module loaded for the first time is
    # adbwire's own or part of the standard library.
    assert not [m for m, v in sys.modules.items() if m.split(".")[0] in TOOLS and v]
    new = {
        m
        for m in set(sys.modules) - before
        if sys.modules[m] is not None
        and m.split(".")[0] != "adbwire"
        and m.split(".")[0] not in sys.stdlib_module_names
    }
    assert new == set()
