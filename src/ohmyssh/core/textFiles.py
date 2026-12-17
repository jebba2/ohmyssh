"""Opening text files in an editor that is already installed, independent of any GUI.

This module decides whether a file is text, builds the command that opens it,
and picks a safe local name for the working copy of a remote file. Starting
the editor is left to the caller.

The editor is the platform's own unless ``text_editor`` in ``config.toml``
names another. A file is never handed to whatever its extension is associated
with, because for a script fetched from a server that would run it. That rules
out ``xdg-open`` on Linux, where there is no single editor every desktop has,
so the first installed one from a list of the common desktops' editors is used.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

# How much of a file is read to decide whether it is text.
TEXT_SAMPLE_BYTES = 8192
# A remote file is downloaded to be opened and uploaded on every save, so big ones are refused.
MAX_REMOTE_EDIT_BYTES = 10 * 1024 * 1024
MAX_LOCAL_NAME_LENGTH = 100
# A shortened name keeps its extension unless the "extension" is longer than this.
MAX_KEPT_SUFFIX_LENGTH = 20

_UTF16_BYTE_ORDER_MARKS = (b"\xff\xfe", b"\xfe\xff")
_BATCH_SUFFIXES = (".bat", ".cmd")
_WINDOWS_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"} | {f"COM{n}" for n in range(1, 10)} | {f"LPT{n}" for n in range(1, 10)}
)
_PLAIN_NAME_PUNCTUATION = " ._-"
# The graphical text editors of the common Linux desktops, in the order they are looked for.
_LINUX_TEXT_EDITORS = (
    "gnome-text-editor",
    "gedit",
    "kate",
    "kwrite",
    "mousepad",
    "xed",
    "pluma",
    "featherpad",
    "leafpad",
)


class EditorError(Exception):
    """No usable text editor could be worked out."""


def looksLikeText(path: Path) -> bool:
    """True when the start of the file holds no NUL byte, or it is UTF-16 with a byte order mark.

    Raises OSError if the file cannot be read.
    """
    with path.open("rb") as handle:
        sample = handle.read(TEXT_SAMPLE_BYTES)
    return sample.startswith(_UTF16_BYTE_ORDER_MARKS) or b"\x00" not in sample


def _platformEditor(platform: str, environment: Mapping[str, str]) -> list[str]:
    """The command for the platform's own text editor. Raises EditorError when Linux has none of the known ones."""
    if platform == "win32":
        # The full path, so a notepad.exe planted in the current folder or on PATH never runs.
        return [str(Path(environment["SystemRoot"]) / "System32" / "notepad.exe")]
    if platform == "darwin":
        return ["/usr/bin/open", "-t"]
    for editor in _LINUX_TEXT_EDITORS:
        program = shutil.which(editor, path=environment.get("PATH"))
        if program is not None:
            return [program]
    raise EditorError("No text editor was found; set text_editor in config.toml to the one you use")


def _refuseBatchFile(program: str) -> None:
    if Path(program).suffix.lower() in _BATCH_SUFFIXES:
        raise EditorError(
            f"The text editor {program} is a batch file, which cannot be given file names safely; "
            "set text_editor in config.toml to the editor's own program"
        )


def editorCommand(
    editor: str,
    path: Path,
    platform: str = sys.platform,
    environment: Mapping[str, str] | None = None,
) -> list[str]:
    """The command that opens ``path`` in a text editor, program first.

    ``editor`` is the ``text_editor`` setting: empty for the platform's own
    editor, otherwise a program name or path, or on macOS an ``.app`` bundle.
    Raises EditorError when no editor is found or the named one is a batch file.
    """
    environment = os.environ if environment is None else environment
    if not editor:
        return [*_platformEditor(platform, environment), str(path)]
    if platform == "darwin" and editor.endswith(".app"):
        return ["/usr/bin/open", "-a", editor, str(path)]
    _refuseBatchFile(editor)
    program = shutil.which(editor, path=environment.get("PATH"))
    if program is None:
        raise EditorError(f"The text editor {editor} was not found; check text_editor in config.toml")
    _refuseBatchFile(program)
    return [program, str(path)]


def safeLocalName(remoteName: str) -> str:
    """A file name for the local working copy of a remote file that is safe on every platform.

    Letters, digits, spaces, dots, dashes, and underscores are kept, so most
    names survive and an editor still recognises the type from the extension.
    Everything else becomes an underscore, since a remote name is chosen by
    the server and may hold characters a local file system or a command line
    treats specially. Windows device names get an underscore in front.
    """
    cleaned = "".join(char if char.isalnum() or char in _PLAIN_NAME_PUNCTUATION else "_" for char in remoteName)
    cleaned = cleaned.strip().rstrip(". ")
    if not cleaned:
        return "file"
    if cleaned.split(".")[0].upper() in _WINDOWS_DEVICE_NAMES:
        cleaned = "_" + cleaned
    if len(cleaned) > MAX_LOCAL_NAME_LENGTH:
        suffix = Path(cleaned).suffix
        if len(suffix) > MAX_KEPT_SUFFIX_LENGTH:
            suffix = ""
        cleaned = cleaned[: MAX_LOCAL_NAME_LENGTH - len(suffix)] + suffix
    return cleaned
