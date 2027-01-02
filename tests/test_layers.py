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
import inspect
import sys
import typing
from importlib.util import resolve_name
from pathlib import Path

import pytest

import adbwire
from adbwire.pin import _PinMixin
from adbwire.state import _DeviceState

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
    "adbwire.shellv2",
    "adbwire.state",
    "adbwire.wire",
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


# What the pin mixin may give a device: the read-device API of the tools built
# on adbwire, of which adbwire supplies the pin part. Kept as literal data.
READ_DEVICE_METHODS = frozenset(
    {
        "api_level",
        "can_repin",
        "check_pin",
        "diagnose_tap_window",
        "display_for_image",
        "dump",
        "focused_window",
        "foreground",
        "home_package",
        "identity",
        "info",
        "is_emulator",
        "keyboard_shown",
        "launcher_activity",
        "package_uid",
        "pin_epoch",
        "pin_transport",
        "pin_watch",
        "pinned_identity",
        "reconnects",
        "repins",
        "screenshot",
        "serial",
        "set_pin_watch",
        "transport_id",
        "window_at",
    }
)
# The methods that send input or change the device. No class of adbwire may
# declare them, and a device gets none of them from the pin mixin.
SEND_NAMES = frozenset(
    {
        "tap",
        "_wheel_scroll",
        "_wheel_supported",
        "swipe",
        "scroll",
        "scroll_display",
        "key",
        "type_text",
        "paste_text",
        "_type_piece",
        "launch",
        "_launch",
        "_launch_component",
        "_start_component",
        "_start_component_after_stop",
        "_check_no_failure",
        "_launch_steps",
        "_start",
        "stop_app",
        "_force_stop",
    }
)
SEND_METHODS = frozenset(
    {
        "key",
        "launch",
        "paste_text",
        "scroll",
        "scroll_display",
        "stop_app",
        "swipe",
        "tap",
        "type_text",
        "vibrate",
    }
)


# Helper names that the tools built on adbwire define in their own classes
# for the paste route (setting the clipboard, and checking the field before
# pasting). A device class puts the pin mixin ahead of those classes, so a
# helper of the same name in the pin mixin or in the device state would
# replace the tool's own and break its calls. Kept as literal data.
DOWNSTREAM_HELPER_NAMES = frozenset(
    {
        "_time",
        "_dispatch",
        "_helper_jar",
        "_start_helper",
        "_set_clip",
        "_clear_clip",
        "_prove_boot",
        "_stream_failed",
        "_send_stream",
        "_helper_said",
        "_left_behind",
        "_release",
        "_remove_helper",
        "_cleanup_command",
        "_cleanup_shell",
        "paste_text",
        "_route",
        "_guard",
        "_read_field",
        "_read_elements",
        "_focused",
        "_paste_steps",
        "_recheck",
        "_press_paste",
        "_epoch_unmoved",
        "_epoch_moved",
        "_stale_screen",
        "_late_key",
        "_scrub_pin",
        "_sanitised",
        "_interrupted_report",
        "_verify",
        "_not_verified",
    }
)


def stored_in(cls: type, name: str) -> object:
    """Return the attribute `name` as stored in the class that defines it."""
    return next(vars(c)[name] for c in cls.__mro__ if name in vars(c))


def is_method_or_property(value: object) -> bool:
    return inspect.isfunction(value) or isinstance(value, property)


def module_assigns(path: Path) -> set[str]:
    """Names assigned at module level in the file."""
    names: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def module_defs(path: Path) -> set[str]:
    """Functions and classes defined at module level in the file."""
    return {
        n.name
        for n in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    }


def class_declared(path: Path, class_name: str) -> set[str]:
    """Method names declared anywhere in the class body, TYPE_CHECKING included."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return {
                n.name
                for n in ast.walk(node)
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
            }
    raise AssertionError(f"{class_name} not found in {path}")


def self_assigned(source: str, class_name: str) -> set[str]:
    """Names that the class assigns on ``self`` in any of its methods."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return {
                n.attr
                for n in ast.walk(node)
                if isinstance(n, ast.Attribute)
                and isinstance(n.ctx, ast.Store)
                and isinstance(n.value, ast.Name)
                and n.value.id == "self"
            }
    raise AssertionError(f"{class_name} not found")


def test_every_form_of_assignment_to_self_is_found() -> None:
    source = """
class Example:
    def method(self, other):
        self.plain = self.read
        self.annotated: int = 1
        self.counted += 1
        self.first, (self.second, *self.rest) = other
        for self.each in other: pass
        with other as self.opened: pass
        other.elsewhere = self.called()
"""
    assert self_assigned(source, "Example") == {
        *("plain", "annotated", "counted", "first", "second", "rest"),
        *("each", "opened"),
    }


def test_the_pin_mixin_gives_a_device_only_read_device_names() -> None:
    public = {name for name in dir(_PinMixin) if not name.startswith("_")}
    assert public
    assert public <= READ_DEVICE_METHODS, sorted(public - READ_DEVICE_METHODS)
    for name in public:
        owner = next(cls for cls in _PinMixin.__mro__ if name in vars(cls))
        assert owner is _PinMixin, name
        assert is_method_or_property(vars(owner)[name]), name
    for name in SEND_METHODS | SEND_NAMES:
        assert not hasattr(_PinMixin, name), name


def test_no_class_of_adbwire_defines_a_helper_name_of_the_tools() -> None:
    assert len(DOWNSTREAM_HELPER_NAMES) == 33
    # No other base: whatever the mixin inherits comes ahead of the tools'
    # own classes in a device class, as the mixin's own names do.
    assert _PinMixin.__mro__ == (_PinMixin, _DeviceState, object)
    for cls in _PinMixin.__mro__[:-1]:
        defined = DOWNSTREAM_HELPER_NAMES & set(vars(cls))
        assert not defined, (cls.__name__, sorted(defined))
        annotated = DOWNSTREAM_HELPER_NAMES & set(inspect.get_annotations(cls))
        assert not annotated, (cls.__name__, sorted(annotated))
        source = sys.modules[cls.__module__].__file__
        assert source is not None
        declared = DOWNSTREAM_HELPER_NAMES & class_declared(Path(source), cls.__name__)
        assert not declared, (cls.__name__, sorted(declared))
        # An attribute of the instance hides a method of the same name.
        assigned = self_assigned(Path(source).read_text(encoding="utf-8"), cls.__name__)
        assert "_epoch" in assigned, cls.__name__
        hidden = DOWNSTREAM_HELPER_NAMES & assigned
        assert not hidden, (cls.__name__, sorted(hidden))


def functions_of(cls: type) -> list[tuple[str, object]]:
    """Return `__init__` and each public method and property function of `cls`."""
    found: list[tuple[str, object]] = []
    for attr in sorted(dir(cls)):
        if attr.startswith("_") and attr != "__init__":
            continue
        member = inspect.getattr_static(cls, attr)
        function = member.fget if isinstance(member, property) else member
        if inspect.isfunction(function):
            found.append((attr, function))
    return found


def test_public_device_annotations_resolve_at_run_time() -> None:
    # The classes keep no run-time annotation (the names they use only for
    # the type checker are not importable at run time).
    assert typing.get_type_hints(_PinMixin) == {}
    assert typing.get_type_hints(_DeviceState) == {}
    for name in sorted(name for name in dir(_PinMixin) if not name.startswith("_")):
        value = stored_in(_PinMixin, name)
        function = value.fget if isinstance(value, property) else value
        typing.get_type_hints(function)
    # The constructor of the device state, and of the pin mixin if it has one.
    assert "__init__" in vars(_DeviceState)
    typing.get_type_hints(_DeviceState.__init__)
    for _attr, function in functions_of(_PinMixin):
        typing.get_type_hints(function)


def public_objects() -> list[tuple[str, object]]:
    """The functions and classes of adbwire that other packages re-export."""
    from adbwire import adb, errors, select

    found: list[tuple[str, object]] = [
        ("adbwire.adb.DeviceInfo", adb.DeviceInfo),
        ("adbwire.adb.AdbClient", adb.AdbClient),
        ("adbwire.adb.find_adb", adb.find_adb),
        ("adbwire.adb.resolve_server_address", adb.resolve_server_address),
        ("adbwire.select.select_device", select.select_device),
        ("adbwire.select.devices", select.devices),
        ("adbwire.select.device_details", select.device_details),
        ("adbwire.select.DeviceDetails", select.DeviceDetails),
        ("adbwire.select.DeviceIdentity", select.DeviceIdentity),
    ]
    found += [
        (f"adbwire.errors.{name}", getattr(errors, name)) for name in errors.__all__
    ]
    expanded: list[tuple[str, object]] = []
    for name, value in found:
        expanded.append((name, value))
        if inspect.isclass(value):
            expanded += [
                (f"{name}.{attr}", function) for attr, function in functions_of(value)
            ]
    return expanded


def test_the_annotations_of_the_exported_objects_resolve() -> None:
    objects = public_objects()
    names = {name for name, _ in objects}
    assert {
        "adbwire.select.select_device",
        "adbwire.select.devices",
        "adbwire.select.device_details",
        "adbwire.adb.DeviceInfo",
        "adbwire.adb.AdbClient",
        "adbwire.adb.AdbClient.__init__",
        "adbwire.adb.AdbClient.shell",
        "adbwire.adb.AdbClient.push",
        "adbwire.adb.AdbClient.open_exec",
        "adbwire.adb.find_adb",
        "adbwire.adb.resolve_server_address",
        "adbwire.errors.AdbwireError.__init__",
        "adbwire.errors.AdbVariableError",
    } <= names
    for name, value in objects:
        try:
            typing.get_type_hints(value)
        except Exception as error:
            raise AssertionError(f"{name}: {error!r}") from error


def test_the_fixed_floor_is_defined_in_pin_only_and_no_tool_script() -> None:
    # The start of a tool's own script (stateset's vibrate script) belongs to
    # that tool, which declares it in its own `_CHANGING_PREFIXES`.
    assert "_FIXED_FLOOR" in module_assigns(SOURCE_DIR / "pin.py")
    for path in sources():
        assert "_SCRIPT_START" not in module_assigns(path), path.name
        if path.name != "pin.py":
            assert "_FIXED_FLOOR" not in module_assigns(path), path.name


def test_package_rule_is_defined_in_packagename_only() -> None:
    home = SOURCE_DIR / "packagename.py"
    assert "check_package" in module_defs(home)
    assert {"PACKAGE_PATTERN", "MAX_PACKAGE_LENGTH"} <= module_assigns(home)
    for path in sources():
        if path != home:
            assert "check_package" not in module_defs(path), path.name
            assert not {"PACKAGE_PATTERN", "MAX_PACKAGE_LENGTH"} & module_assigns(
                path
            ), path.name


def test_the_device_state_declares_no_send_method() -> None:
    # Also under TYPE_CHECKING: a declaration there is what the type checker
    # offers a device of a tool built on adbwire.
    assert len(SEND_NAMES) == 20
    declared = class_declared(SOURCE_DIR / "state.py", "_DeviceState")
    assert not SEND_NAMES & declared, sorted(SEND_NAMES & declared)
    pin_declared = class_declared(SOURCE_DIR / "pin.py", "_PinMixin")
    assert not SEND_NAMES & pin_declared, sorted(SEND_NAMES & pin_declared)
