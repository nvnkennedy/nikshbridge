"""M2 (item 25, the picture "M2 Folders", OKed 18.12.): saved sessions can sit in folders, one level deep. A folder opens and closes like
a group and remembers that. Right-click "Move to folder" (the folders, No folder, New folder...) and dragging onto a folder move a session.
Deleting a folder asks, and its sessions go to "No folder", never away. sessions.json keeps a folder name per session."""
import pytest

pytest.importorskip("PySide6")


@pytest.fixture
def store(tmp_path, monkeypatch):
    from nikshbridge.gui import sessions
    monkeypatch.setattr(sessions, "_FILE", str(tmp_path / "sessions.json"))
    made = sessions.SessionStore()
    for name, host in (("HU QNX", "169.254.10.2"), ("HU Linux", "192.168.10.5"), ("Lab server", "10.0.0.4")):
        made.save_without_secrets({"name": name, "type": "ssh", "host": host, "user": "root"})
    return made


def test_a_folder_is_a_name_per_session_and_deleting_it_keeps_the_sessions(store):
    store.set_folder(["HU QNX", "HU Linux"], "Bench left")
    assert store.folders() == ["Bench left"] and store.folder_of("HU QNX") == "Bench left" and store.folder_of("Lab server") == ""
    import json
    from nikshbridge.gui import sessions
    on_disk = json.load(open(sessions._FILE, encoding="utf-8"))
    assert {s["name"]: s.get("folder") for s in on_disk} == {"HU QNX": "Bench left", "HU Linux": "Bench left", "Lab server": None}
    store.delete_folder("Bench left")
    assert store.folders() == [] and store.names() == ["HU QNX", "HU Linux", "Lab server"]
    assert all("folder" not in s for s in store.sessions)


def test_an_edit_or_a_rename_keeps_the_folder(store):
    store.set_folder(["HU QNX"], "Bench left")
    store.save({"name": "HU QNX", "type": "ssh", "host": "169.254.10.3", "user": "root"})         # (the dialog's result has no folder)
    assert store.folder_of("HU QNX") == "Bench left"
    store.save_without_secrets({"name": "HU QNX", "type": "ssh", "host": "169.254.10.4", "user": "root"}, overwrite=True)
    assert store.folder_of("HU QNX") == "Bench left"
    assert store.rename("HU QNX", "HU QNX 2") and store.folder_of("HU QNX 2") == "Bench left"


def _rows(lst):
    from nikshbridge.gui.sessions_panel import ROLE_FOLDER, ROLE_KIND
    return [(lst.item(i).data(ROLE_KIND), lst.item(i).text(), lst.item(i).data(ROLE_FOLDER), lst.item(i).isHidden())
            for i in range(lst.count())]


@pytest.fixture
def window(gui, store, monkeypatch):
    from nikshbridge.gui import main_window
    made = main_window.MainWindow()
    made.store = store
    made.resize(1400, 800)
    made.show()
    made.refresh_sessions()
    yield made
    made.shut_down()
    made.deleteLater()


def test_the_list_shows_folders_first_then_the_rest_and_a_folder_folds(gui, window):
    from nikshbridge.gui import settings
    window.move_to_folder(["HU QNX", "HU Linux"], "Bench left")
    rows = [r for r in _rows(window.session_list) if r[0] in ("folder", "saved")]
    assert rows == [("folder", "Bench left", "Bench left", False), ("saved", "HU QNX", "Bench left", False),
                    ("saved", "HU Linux", "Bench left", False), ("saved", "Lab server", None, False)], rows
    lst = window.session_list
    header = next(lst.item(i) for i in range(lst.count()) if lst.item(i).text() == "Bench left")
    lst.itemClicked.emit(header)
    assert [r[3] for r in _rows(lst) if r[2] == "Bench left" and r[0] == "saved"] == [True, True]
    assert "Bench left" in settings.get("folders_folded")
    window.refresh_sessions()                                    # (it remembers)
    assert [r[3] for r in _rows(lst) if r[2] == "Bench left" and r[0] == "saved"] == [True, True]
    window.quick.setText("linux")                                # (a search finds inside a closed folder)
    gui(lambda: False, 0.1)
    assert [r[1] for r in _rows(lst) if r[0] == "saved" and not r[3]] == ["HU Linux"]
    window.quick.setText("")
    header = next(lst.item(i) for i in range(lst.count()) if lst.item(i).text() == "Bench left")
    lst.itemClicked.emit(header)
    assert "Bench left" not in settings.get("folders_folded")


def test_the_menu_moves_to_a_folder_no_folder_and_a_new_folder(gui, window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    window.move_to_folder(["HU QNX"], "Bench left")
    menu = window._folder_menu("Lab server")
    texts = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert texts == ["Bench left", "No folder", "New folder…"]
    assert [a.isChecked() for a in menu.actions() if not a.isSeparator()][:2] == [False, True]
    next(a for a in menu.actions() if a.text() == "Bench left").trigger()
    assert window.store.folder_of("Lab server") == "Bench left"
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("  Phones ", True)))
    next(a for a in window._folder_menu("Lab server").actions() if a.text() == "New folder…").trigger()
    assert window.store.folder_of("Lab server") == "Phones"
    next(a for a in window._folder_menu("Lab server").actions() if a.text() == "No folder").trigger()
    assert window.store.folder_of("Lab server") == ""


def test_deleting_a_folder_asks_and_its_sessions_go_to_no_folder(gui, window, monkeypatch):
    from nikshbridge.gui import main_window
    window.move_to_folder(["HU QNX", "HU Linux"], "Bench left")
    monkeypatch.setattr(main_window, "_ask", lambda box, yes: False)
    window.delete_folder("Bench left")
    assert window.store.folder_of("HU QNX") == "Bench left"
    monkeypatch.setattr(main_window, "_ask", lambda box, yes: True)
    window.delete_folder("Bench left")
    assert window.store.folders() == [] and window.store.names() == ["HU QNX", "HU Linux", "Lab server"]
    assert not [r for r in _rows(window.session_list) if r[0] == "folder"]


def test_dragging_a_session_onto_a_folder_moves_it(gui, window):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    from PySide6.QtWidgets import QApplication
    window.move_to_folder(["HU QNX"], "Bench left")
    lst = window.session_list
    find = {lst.item(i).text(): lst.item(i) for i in range(lst.count())}
    mime = lst.model().mimeData([lst.indexFromItem(find["Lab server"])])
    lst.setCurrentItem(find["Lab server"])
    spot = QPointF(lst.visualItemRect(find["Bench left"]).center())
    # (as a real drag: Qt gives the drop to the widget that took the drag's entering and moving)
    for made in (QDragEnterEvent(spot.toPoint(), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier),
                 QDragMoveEvent(spot.toPoint(), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)):
        QApplication.sendEvent(lst.viewport(), made)
        assert made.isAccepted()
    assert window._sessions_panel.drop_folder == "Bench left"                  # (the folder is marked)
    QApplication.sendEvent(lst.viewport(), QDropEvent(spot, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier))
    assert gui(lambda: window.store.folder_of("Lab server") == "Bench left", 5)
    assert sorted(r[1] for r in _rows(lst) if r[0] == "saved") == ["HU Linux", "HU QNX", "Lab server"]     # (each once)
    assert window._sessions_panel.drop_folder is None
