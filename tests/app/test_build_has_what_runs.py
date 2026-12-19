"""(19.12.: the built program stopped at the start - "No module named 'PySide6.QtNetwork'" - because the build left out a module that
one_window began to use; the tests run from the source with all of PySide6 and could not see it.) The build leaves out no module that
NikShBridge imports."""
import ast
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _leave_out():
    spec = importlib.util.spec_from_file_location("build_app", ROOT / "tools" / "build_app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return set(module.LEAVE_OUT)


def _imported():
    found = {}
    for path in (ROOT / "nikshbridge").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else []
            for name in names:
                found.setdefault(name, path.relative_to(ROOT).as_posix())
    return found


def test_the_build_leaves_out_nothing_that_is_imported():
    left_out, imported = _leave_out(), _imported()
    wrong = {name: where for name, where in imported.items()
             if any(name == out or name.startswith(out + ".") for out in left_out)}
    assert not wrong, f"the build leaves out what these import: {wrong}"
