"""Working copies of remote files that are open in a text editor.

Each remote file opened from the SFTP tab is downloaded into a folder of its
own under the working directory. A timer looks at the copies, and one that
has been saved is written back to the host through the bridge.

The copies are watched with a timer and not with file system events because
many editors save by writing a new file and renaming it over the old one,
which silently ends an event watch on the old file.
"""

from __future__ import annotations

import posixpath
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ohmyssh.core.sftp import FileEntry
from ohmyssh.core.textFiles import safeLocalName
from ohmyssh.ui.sftpBridge import SftpBridge

SAVE_CHECK_INTERVAL_MS = 1000

# A local file's modified time in nanoseconds and its size, enough to notice a save.
FileSignature = tuple[int, int]


def _signature(path: Path) -> FileSignature:
    info = path.stat()
    return info.st_mtime_ns, info.st_size


@dataclass
class _WorkingCopy:
    """One remote file and the local copy the editor has open."""

    remotePath: str
    localPath: Path
    # The copy as it was downloaded or as it was last handed to the host.
    handled: FileSignature
    # What the last check saw. A save is taken once two checks in a row agree,
    # so a file the editor is still writing is left alone.
    lastSeen: FileSignature


class RemoteEdits(QObject):
    """Fetches working copies, sends saved ones back, and removes them all at the end."""

    # A working copy has arrived and can be opened: its local path.
    copyReady = Signal(str)
    # Something the user should read, such as a save that went through.
    statusChanged = Signal(str)

    def __init__(
        self,
        bridge: SftpBridge,
        hostName: str,
        copiesDir: Path,
        confirm: Callable[[str], bool],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._bridge = bridge
        self._hostName = hostName
        self._copiesDir = copiesDir
        self._confirm = confirm
        self._folders: list[Path] = []
        self._copies: list[_WorkingCopy] = []
        self._saveCheckTimer = QTimer(self)
        self._saveCheckTimer.setInterval(SAVE_CHECK_INTERVAL_MS)
        self._saveCheckTimer.timeout.connect(self._sendSavedCopies)
        bridge.editCopyFetched.connect(self._onFetched)
        bridge.editSaved.connect(self._onSaved)
        bridge.editConflict.connect(self._onConflict)

    def copyOf(self, remotePath: str) -> Path | None:
        """The working copy already open for a remote file, or None."""
        for copy in self._copies:
            if copy.remotePath == remotePath:
                return copy.localPath
        return None

    def fetch(self, entry: FileEntry) -> None:
        """Download a remote file into a new folder of its own; ``copyReady`` follows. Raises OSError."""
        self._copiesDir.mkdir(parents=True, exist_ok=True)
        # mkdtemp makes the folder private to this user, as a remote file may hold secrets.
        folder = Path(tempfile.mkdtemp(dir=self._copiesDir))
        self._folders.append(folder)
        self._bridge.fetchForEditing(entry.path, folder / safeLocalName(entry.name))

    def discard(self, localPath: Path) -> None:
        """Stop watching a working copy and remove it."""
        self._copies = [copy for copy in self._copies if copy.localPath != localPath]
        self._removeFolder(localPath.parent)
        if not self._copies:
            self._saveCheckTimer.stop()

    def shutdown(self) -> None:
        """Stop watching and remove every working copy. Safe to call repeatedly."""
        self._saveCheckTimer.stop()
        self._copies = []
        for folder in list(self._folders):
            self._removeFolder(folder)

    def _removeFolder(self, folder: Path) -> None:
        # An editor may still hold the file open; whatever cannot be removed is left behind.
        shutil.rmtree(folder, ignore_errors=True)
        if folder in self._folders:
            self._folders.remove(folder)

    def _onFetched(self, remotePath: str, localPath: str) -> None:
        local = Path(localPath)
        try:
            signature = _signature(local)
        except OSError as error:
            self.statusChanged.emit(f"Could not read the working copy of {posixpath.basename(remotePath)}: {error}")
            return
        self._copies.append(_WorkingCopy(remotePath, local, handled=signature, lastSeen=signature))
        self._saveCheckTimer.start()
        self.copyReady.emit(localPath)

    def _sendSavedCopies(self) -> None:
        """Hand every copy that was saved since the last time, and has stopped changing, to the host."""
        for copy in self._copies:
            try:
                signature = _signature(copy.localPath)
            except OSError:
                # Missing for a moment while an editor swaps a new file in, or deleted for good.
                continue
            if signature != copy.handled and signature == copy.lastSeen:
                copy.handled = signature
                self._bridge.saveEdit(copy.localPath, copy.remotePath, replaceChanged=False)
            copy.lastSeen = signature

    def _onSaved(self, remotePath: str) -> None:
        self.statusChanged.emit(f"Saved {posixpath.basename(remotePath)} to {self._hostName}")

    def _onConflict(self, remotePath: str, localPath: str) -> None:
        name = posixpath.basename(remotePath)
        if self._confirm(f"{name} changed on {self._hostName} after you opened it. Replace it with your version?"):
            self._bridge.saveEdit(Path(localPath), remotePath, replaceChanged=True)
        else:
            self.statusChanged.emit(f"{name} was not saved to {self._hostName}")
