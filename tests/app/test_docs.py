"""The references say what the programs take: each command and option, each request and event of a host, the examples."""

import argparse
import importlib.util
import re
from pathlib import Path

import pytest
from conftest import ROOT

from nikshbridge.adb import cli as adb_cli
from nikshbridge.ssh import cli as ssh_cli

ROOT = Path(ROOT)


def text(name):
    return (ROOT / "docs" / name).read_text(encoding="utf-8")


def commands(parser):
    return {name: sub for action in parser._actions if isinstance(action, argparse._SubParsersAction) for name, sub in action.choices.items()}


@pytest.mark.parametrize("name, kind, cli", [("COMMANDS_SSH.md", "ssh", ssh_cli), ("COMMANDS_ADB.md", "adb", adb_cli)])
def test_every_command_is_documented_and_no_other(name, kind, cli):
    written = set(re.findall(rf"(?m)^### `nikshbridge {kind} ([a-z-]+)`", text(name)))
    assert written == set(commands(cli.build_parser()))


@pytest.mark.parametrize("name, cli", [("COMMANDS_SSH.md", ssh_cli), ("COMMANDS_ADB.md", adb_cli)])
def test_every_long_option_is_documented(name, cli):
    page = text(name)
    missing = {f"{command} {option}" for command, parser in commands(cli.build_parser()).items() for action in parser._actions
               if action.help != argparse.SUPPRESS for option in action.option_strings if option.startswith("--") and option != "--help" and option not in page}
    assert not missing


def test_every_request_of_a_host_is_documented():
    from nikshbridge.gui import control
    page = text("HOSTS.md")
    names = {n[4:] for c in vars(control).values() if isinstance(c, type) for n in vars(c) if n.startswith("cmd_")}
    assert len(names) > 30 and not {n for n in names if f"`{n}`" not in page}


def test_every_public_name_of_the_widget_is_documented():
    from nikshbridge.gui.embed import NikShBridgeWidget
    page = text("HOSTS.md")
    names = {n for n in vars(NikShBridgeWidget) if not n.startswith("_") and not n[0].isupper() and callable(getattr(NikShBridgeWidget, n))}
    qt = {"closeEvent", "resizeEvent", "minimumSizeHint", "sizeHint", "event", "eventFilter", "changeEvent", "showEvent", "hideEvent", "focusInEvent"}
    assert not {n for n in names - qt if n not in page}


def test_the_menus_hosts_md_names_are_the_windows(gui):
    """(It named File, Edit, View, Session, Themes, Help: Shell Central's menus.) The list of the menus is the window's, and each
    "menu:..." place written there is one in them."""
    from nikshbridge.gui import qtutil
    from nikshbridge.gui.control import _plain
    from nikshbridge.gui.embed import NikShBridgeWidget
    widget, places = NikShBridgeWidget(), set()

    def walk(menu, place):
        for action in menu.actions():
            here = f"{place}/{_plain(action.text())}"
            if qtutil.menu_of(action) is not None:
                walk(qtutil.menu_of(action), here)
            elif not action.isSeparator():
                places.add(here)
    try:
        titles = [_plain(menu.title()) for menu in widget.menus()]
        for menu in widget.menus():
            walk(menu, "menu:" + _plain(menu.title()))
    finally:
        widget.shutdown()
        widget.deleteLater()
    assert qtutil.wait_parked(15)
    page = text("HOSTS.md")
    written = set(re.findall(r'"(menu:[^"]+)"', page))
    assert written and not written - places, sorted(written - places)
    assert re.search(r"NikShBridge's menus \(([^)]+)\)", page).group(1).split(", ") == titles


def test_docs_without_a_browser_open_the_readme_the_package_carries(monkeypatch):
    """(Shell Central opened the README in its package; here it looked for one that is not there.) No browser for the web page: the
    README an installed NikShBridge carries opens instead, from a wheel too."""
    import webbrowser
    from urllib.parse import urlparse
    from urllib.request import url2pathname
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or url.startswith("file:"))
    assert ssh_cli.open_docs() == 0
    assert opened[0] == ssh_cli.DOCS_URL and len(opened) == 2 and opened[1].startswith("file:"), opened
    assert "# NikShBridge" in Path(url2pathname(urlparse(opened[1]).path)).read_text(encoding="utf-8")


def test_links_inside_the_references_lead_somewhere():
    for name in ("HOSTS.md", "COMMANDS_SSH.md", "COMMANDS_ADB.md"):
        page = text(name)
        heads = {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in re.findall(r"(?m)^#+ (.+)$", page)}
        broken = {link for link in re.findall(r"\]\(#([^)]+)\)", page) if link not in heads}
        assert not broken, f"{name}: {sorted(broken)[:8]}"


PAGES = ["README.md", "docs/DESIGN.md", "docs/UPSTREAM.md", "docs/HOSTS.md", "docs/COMMANDS_SSH.md", "docs/COMMANDS_ADB.md"]
OURS = re.compile(r"https://(?:github\.com/nvnkennedy/nikshbridge/(?:blob|tree)|raw\.githubusercontent\.com/nvnkennedy/nikshbridge)/main/")


@pytest.mark.parametrize("name", PAGES)
def test_every_file_a_page_links_to_or_names_is_there(name):
    page = (ROOT / name).read_text(encoding="utf-8")
    links = [link for link in re.findall(r"""(?:\]\(|src=")([^)"#]+)""", page)]
    files = {ROOT / OURS.sub("", link) for link in links if OURS.match(link)} | {(ROOT / name).parent / link for link in links if "://" not in link}
    files |= {ROOT / path for path in re.findall(r"`((?:tests|examples|docs|tools)/[\w/.-]+\.\w+)`", page)}
    assert not {str(f) for f in files if not f.exists()}


def test_the_readme_names_every_part_and_commands_that_exist():
    page = (ROOT / "README.md").read_text(encoding="utf-8")
    extras = re.findall(r"(?m)^(\w+) = \[", (ROOT / "pyproject.toml").read_text(encoding="utf-8").split("optional-dependencies]")[1].split("\n[")[0])
    assert set(re.findall(r"`nikshbridge\[(\w+)\]`", page)) == set(extras) - {"test"}
    lines = re.findall(r"(?m)^nikshbridge (adb|ssh) (.+)$", page)
    assert len(lines) > 4
    for kind, rest in lines:
        {"adb": adb_cli, "ssh": ssh_cli}[kind].build_parser().parse_args(rest.split())      # (a usage error ends the program)


def test_the_python_of_the_readme_names_what_there_is():
    blocks = re.findall(r"(?s)```python\n(.*?)```", (ROOT / "README.md").read_text(encoding="utf-8"))
    assert len(blocks) == 2
    for block in blocks:
        line = next(text for text in block.splitlines() if text.startswith("from "))
        names = {}
        compile(block, "README.md", "exec")
        exec(line, names)
        assert all(hasattr(names[handler], call) for handler, call in re.findall(r"with (\w+)\(.*\n +print\(\w+\.(\w+)\(", block))


@pytest.mark.parametrize("path", sorted((ROOT / "examples").glob("*.py")), ids=lambda p: p.name)
def test_the_examples_load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


def test_the_website_shows_and_links_only_what_is_there():
    """docs/index.html (GitHub Pages): its pictures and icons are beside it, and each link into the repository names a file or
    folder that exists on main."""
    page = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    local = [link for link in re.findall(r"""(?:src|href)="([^"#]+)""", page) if "://" not in link and not link.startswith("mailto:")]
    assert local and not {link for link in local if not (ROOT / "docs" / link).exists()}
    ours = re.findall(r"https://github\.com/nvnkennedy/nikshbridge/(?:blob|tree)/main/([^\"#]+)", page)
    assert ours and not {path for path in ours if not (ROOT / path).exists()}
