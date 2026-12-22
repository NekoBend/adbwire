"""The tests and their helpers need none of the tools built on adbwire.

Every module under tests/, a helper that pytest does not collect included,
imports while none of those tools can be imported.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import selectors
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from adbwire import adb

if TYPE_CHECKING:
    from collections.abc import Sequence
    from importlib.machinery import ModuleSpec
    from types import ModuleType

    import pytest

# The packages built on adbwire, which adbwire's tests must not need.
OTHERS = ("adbguest", "stateset", "uicrawl", "uidrive", "uiprobe")


class _Blocker(importlib.abc.MetaPathFinder):
    """Refuse every module of the other packages."""

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,  # noqa: ARG002
        target: ModuleType | None = None,  # noqa: ARG002
    ) -> ModuleSpec | None:
        if fullname.split(".")[0] in OTHERS:
            msg = f"blocked: {fullname}"
            raise ImportError(msg)
        return None


def _ours(name: str) -> bool:
    top = name.split(".")[0]
    return top == "tests" or top in OTHERS


def test_every_test_module_imports_without_the_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # tests/ as the `tests` package, with the other packages blocked: every
    # module of it imports. The modules are imported afresh and taken away
    # again; the connect diagnostic of the fresh copy is undone with
    # monkeypatch.
    folder = Path(__file__).parent
    names = sorted(
        ".".join(p.relative_to(folder).with_suffix("").parts)
        for p in folder.rglob("*.py")
        if p != folder / "__init__.py"
    )
    assert {"conftest", "fake_adb_server", "helpers", "test_adb"} <= set(names)
    monkeypatch.setattr(adb, "_connect_sliced", adb._connect_sliced)
    monkeypatch.setattr(selectors, "DefaultSelector", selectors.DefaultSelector)
    saved = {name: module for name, module in sys.modules.items() if _ours(name)}
    for name in saved:
        del sys.modules[name]
    blocker = _Blocker()
    sys.meta_path.insert(0, blocker)
    try:
        spec = importlib.util.spec_from_file_location(
            "tests", folder / "__init__.py", submodule_search_locations=[str(folder)]
        )
        assert spec is not None
        assert spec.loader is not None
        package = importlib.util.module_from_spec(spec)
        sys.modules["tests"] = package
        spec.loader.exec_module(package)
        for name in names:
            importlib.import_module(f"tests.{name}")
        loaded = sorted(name for name in sys.modules if name.split(".")[0] in OTHERS)
        assert loaded == []
    finally:
        sys.meta_path.remove(blocker)
        for name in [name for name in sys.modules if _ours(name)]:
            del sys.modules[name]
        sys.modules.update(saved)
