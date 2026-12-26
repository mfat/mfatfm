"""Windows' folders, without Windows."""


from mfatfm import locations
from mfatfm.common import FileEntry
from mfatfm.pane import _child_toward, _same_path


def test_folders_are_compared_as_windows_does():
    assert _same_path("C:\\Users\\Me", "c:/users/me/")
    assert _same_path("C:\\", "C:/")
    assert not _same_path("C:\\Users", "D:\\Users")
    assert _same_path("/a/", "/a") and not _same_path("/a", "/A")


def test_coming_out_of_a_folder_selects_it():
    assert _child_toward("C:\\", "C:\\Users\\Me") == "Users"
    assert _child_toward("C:\\Users", "c:\\users\\Me\\My Files") == "Me"
    assert _child_toward("C:\\Users", "C:\\Users2") is None
    assert _child_toward("\\\\server\\share", "\\\\server\\share\\Docs") == "Docs"


def test_a_drive_is_not_a_server(monkeypatch):
    monkeypatch.setattr(locations.os, "name", "nt")
    for text in ("C:\\Users", "c:/x", "D:"):
        assert locations.parse_location(text, ["C", "c", "D"]).target is None
    assert locations.parse_location("work:docs", ["work"]).target.host == "work"


def test_names_a_server_has_and_windows_cannot(monkeypatch):
    from mfatfm.common import local_name_problem, safe_extension

    assert local_name_problem("a:b") is None   # fine here
    monkeypatch.setattr("mfatfm.common.os.name", "nt")
    for name in ("a:b", "nul", "..\\\\..\\\\x.exe", "a."):
        assert local_name_problem(name), name
    assert local_name_problem("notes.txt") is None
    assert (safe_extension("a:b.txt"), safe_extension("x.t|t"), safe_extension("nul")) == (".txt", "", "")


def test_hidden_files():
    plain = FileEntry(name="desktop.ini", is_dir=False, size=0, modified=0)
    assert not plain.is_hidden
    assert FileEntry(name=".x", is_dir=False, size=0, modified=0).is_hidden
    assert FileEntry(name="desktop.ini", is_dir=False, size=0, modified=0, hidden=True).is_hidden
