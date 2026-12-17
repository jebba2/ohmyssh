"""Tests for telling text files apart and building the command that opens one in an editor."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from ohmyssh.core.textFiles import (
    TEXT_SAMPLE_BYTES,
    EditorError,
    editorCommand,
    looksLikeText,
    safeLocalName,
)


def test_plain_and_empty_files_look_like_text(tmp_path: Path) -> None:
    plain = tmp_path / "notes.txt"
    plain.write_text("héllo\nworld\n", encoding="utf-8")
    empty = tmp_path / "empty.conf"
    empty.write_bytes(b"")
    assert looksLikeText(plain)
    assert looksLikeText(empty)


def test_a_file_with_a_nul_byte_near_its_start_is_not_text(tmp_path: Path) -> None:
    binary = tmp_path / "program"
    binary.write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64)
    assert not looksLikeText(binary)


def test_utf16_text_with_a_byte_order_mark_is_text_despite_its_nul_bytes(tmp_path: Path) -> None:
    for encoding in ("utf-16-le", "utf-16-be"):
        path = tmp_path / f"{encoding}.txt"
        mark = b"\xff\xfe" if encoding == "utf-16-le" else b"\xfe\xff"
        path.write_bytes(mark + "hello".encode(encoding))
        assert looksLikeText(path)


def test_only_the_start_of_the_file_is_sampled(tmp_path: Path) -> None:
    path = tmp_path / "long.log"
    path.write_bytes(b"a" * TEXT_SAMPLE_BYTES + b"\x00")
    assert looksLikeText(path)


def test_a_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        looksLikeText(tmp_path / "missing.txt")


def test_default_editor_is_notepad_from_the_system_folder_on_windows(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    command = editorCommand("", path, platform="win32", environment={"SystemRoot": r"C:\Windows"})
    assert command == [str(Path(r"C:\Windows") / "System32" / "notepad.exe"), str(path)]


def test_default_editor_is_the_default_text_editor_on_macos(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    assert editorCommand("", path, platform="darwin") == ["/usr/bin/open", "-t", str(path)]


def _installedProgram(folder: Path, name: str) -> Path:
    """Put a program called ``name`` in ``folder``, in the form this system finds by its bare name."""
    folder.mkdir(exist_ok=True)
    program = folder / (f"{name}.exe" if os.name == "nt" else name)
    program.write_bytes(b"")
    program.chmod(0o755)
    return program


def test_default_editor_on_linux_is_the_first_known_text_editor_that_is_installed(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    binDir = tmp_path / "bin"
    # Installed one at a time, each earlier in the order of preference than the one before.
    for name in ("pluma", "gedit"):
        program = _installedProgram(binDir, name)
        command = editorCommand("", path, platform="linux", environment={"PATH": str(binDir)})
        assert Path(command[0]) == program
        assert command[1:] == [str(path)]


def test_default_editor_on_linux_is_never_the_opener_that_goes_by_file_type(tmp_path: Path) -> None:
    """xdg-open picks a program by the file's type, and on some desktops that runs a .desktop file from a server."""
    binDir = tmp_path / "bin"
    _installedProgram(binDir, "xdg-open")
    with pytest.raises(EditorError, match="No text editor was found.*text_editor"):
        editorCommand("", tmp_path / "a.desktop", platform="linux", environment={"PATH": str(binDir)})


def test_a_named_editor_is_resolved_to_its_full_path(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    assert editorCommand(sys.executable, path) == [sys.executable, str(path)]
    interpreterName = Path(sys.executable).name
    searchPath = str(Path(sys.executable).parent)
    command = editorCommand(interpreterName, path, environment={**os.environ, "PATH": searchPath})
    assert Path(command[0]).parent == Path(sys.executable).parent
    assert command[1:] == [str(path)]


def test_a_named_editor_that_is_not_installed_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(EditorError, match="no-such-editor-anywhere.*text_editor"):
        editorCommand("no-such-editor-anywhere", tmp_path / "a.txt")


@pytest.mark.parametrize("name", ["edit.bat", "EDIT.CMD"])
def test_a_batch_file_is_refused_as_an_editor(tmp_path: Path, name: str) -> None:
    """cmd.exe would read characters in the file's name as commands."""
    script = tmp_path / name
    script.write_text("@echo off\n")
    with pytest.raises(EditorError, match="batch file"):
        editorCommand(str(script), tmp_path / "a.txt")


@pytest.mark.skipif(os.name != "nt", reason="only Windows finds a .cmd file from its bare name")
def test_a_bare_name_that_resolves_to_a_batch_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / "myeditor.cmd").write_text("@echo off\n")
    environment = {**os.environ, "PATH": str(tmp_path)}
    with pytest.raises(EditorError, match="batch file"):
        editorCommand("myeditor", tmp_path / "a.txt", environment=environment)


def test_a_macos_app_bundle_is_opened_by_name(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    command = editorCommand("/Applications/Sublime Text.app", path, platform="darwin")
    assert command == ["/usr/bin/open", "-a", "/Applications/Sublime Text.app", str(path)]


@pytest.mark.parametrize(
    "remoteName, expected",
    [
        ("hosts", "hosts"),
        ("nginx.conf", "nginx.conf"),
        ("my notes-v2_final.txt", "my notes-v2_final.txt"),
        ("über.txt", "über.txt"),
        ('a:b*c?"d<e>f|g.txt', "a_b_c__d_e_f_g.txt"),
        ("back\\slash/and&amp%percent^.sh", "back_slash_and_amp_percent_.sh"),
        ("..", "file"),
        ("", "file"),
        (".bashrc", ".bashrc"),
        (" .hidden. ", ".hidden"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("com1.log", "_com1.log"),
        ("console.log", "console.log"),
    ],
)
def test_safe_local_name_keeps_plain_names_and_defuses_the_rest(remoteName: str, expected: str) -> None:
    assert safeLocalName(remoteName) == expected


def test_safe_local_name_keeps_long_names_short_but_keeps_the_extension() -> None:
    name = safeLocalName("x" * 300 + ".yaml")
    assert len(name) <= 100
    assert name.endswith(".yaml")
    # An "extension" too long to be one is cut like the rest of the name.
    assert safeLocalName("a." + "b" * 300) == "a." + "b" * 98
