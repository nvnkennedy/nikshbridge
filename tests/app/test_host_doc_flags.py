"""The host reference names every argument a host gives as JSON true / false, the session_busy event and what a session row says
(Shell Central 1.5.3 checks its own EMBEDDING.md so; here the same on NikShBridge's files: control.py and docs/HOSTS.md)."""
import os
import re

from conftest import ROOT


def test_the_host_doc_says_which_arguments_are_json_booleans():
    from nikshbridge.gui import control
    with open(os.path.join(ROOT, "nikshbridge", "gui", "control.py"), encoding="utf-8") as f:
        flags = set(re.findall(r'_flag\(\s*"(\w+)"', f.read())) | set(control._OPEN_FLAGS)
    with open(os.path.join(ROOT, "docs", "HOSTS.md"), encoding="utf-8") as f:
        doc = f.read()
    said = next((p for p in doc.split("\n\n") if "JSON `true` / `false`" in p), "")
    assert said, "docs/HOSTS.md says nowhere which arguments are JSON true / false"
    assert "must be true or false" in said
    assert [name for name in sorted(flags) if f"`{name}`" not in said] == []
    events = doc[doc.index("### Events"):doc.index("### Ending it")]
    assert "| `session_busy` |" in events
    for word in ("`title`", "`busy`", "`address`"):
        assert word in doc[doc.index("| `sessions` |"):].split("\n")[0], word
    for feature in ("session_title", "busy_commands", "busy_event"):
        assert f"`{feature}`" in doc, feature
