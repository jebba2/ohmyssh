"""Tests for the SFTP bridge that runs the session on worker threads for the GUI."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from ohmyssh.core.connections import ConnectionPool
from ohmyssh.core.hosts import Host
from ohmyssh.core.sftp import FileEntry, TransferProgress, TransferResult
from ohmyssh.core.ssh import SshCredentials
from ohmyssh.core.textFiles import MAX_REMOTE_EDIT_BYTES
from ohmyssh.ui.sftpBridge import SftpBridge
from tests.sshserver import TEST_PASSWORD, TestSshServer, hostFor

WAIT_MS = 10000


def _root(server: TestSshServer) -> Path:
    assert server.sftpRoot is not None
    return server.sftpRoot


@pytest.fixture
def pool(sftpServer: TestSshServer, tmp_path: Path) -> Iterator[ConnectionPool]:
    host = hostFor(sftpServer)
    pool = ConnectionPool(lambda: [host], tmp_path / "kh")
    pool.setCredentials("box", SshCredentials(password=TEST_PASSWORD))
    yield pool
    pool.closeAll()


@pytest.fixture
def bridge(sftpServer: TestSshServer, pool: ConnectionPool) -> Iterator[SftpBridge]:
    bridge = SftpBridge(hostFor(sftpServer), pool)
    yield bridge
    bridge.shutdown()


def test_connects_and_reports_home(qtbot: QtBot, bridge: SftpBridge) -> None:
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS) as blocker:
        bridge.start()
    assert blocker.args == ["/"]
    assert bridge.isConnected()


def test_lists_folders_and_reports_failures(qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge) -> None:
    (_root(sftpServer) / "docs").mkdir()
    (_root(sftpServer) / "docs" / "a.txt").write_bytes(b"abc")
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    with qtbot.waitSignal(bridge.listed, timeout=WAIT_MS) as listed:
        bridge.listDir("/docs")
    assert listed.args is not None
    path, entries = listed.args
    assert path == "/docs"
    assert [(entry.name, entry.size, entry.isDir) for entry in entries] == [("a.txt", 3, False)]
    assert isinstance(entries[0], FileEntry)
    with qtbot.waitSignal(bridge.listFailed, timeout=WAIT_MS) as failed:
        bridge.listDir("/missing")
    assert failed.args is not None
    assert failed.args[0] == "/missing"
    assert "Could not list /missing" in failed.args[1]


def test_remote_operations_report_outcomes(qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge) -> None:
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    with qtbot.waitSignal(bridge.operationDone, timeout=WAIT_MS) as made:
        bridge.mkdir("/new")
    assert made.args == ["Created /new"]
    assert (_root(sftpServer) / "new").is_dir()
    with qtbot.waitSignal(bridge.operationDone, timeout=WAIT_MS) as renamed:
        bridge.rename("/new", "/renamed")
    assert renamed.args == ["Renamed /new to /renamed"]
    with qtbot.waitSignal(bridge.operationDone, timeout=WAIT_MS) as removed:
        bridge.remove("/renamed")
    assert removed.args == ["Removed /renamed"]
    with qtbot.waitSignal(bridge.operationFailed, timeout=WAIT_MS) as failed:
        bridge.remove("/renamed")
    assert failed.args is not None
    assert "Could not remove /renamed" in failed.args[0]


def test_missing_credentials_report_auth_required(
    qtbot: QtBot, sftpServer: TestSshServer, tmp_path: Path
) -> None:
    pool = ConnectionPool(lambda: [], tmp_path / "kh")
    bridge = SftpBridge(hostFor(sftpServer), pool)
    try:
        with qtbot.waitSignal(bridge.authRequired, timeout=WAIT_MS):
            bridge.start()
        assert not bridge.isConnected()
    finally:
        bridge.shutdown()
        pool.closeAll()


def test_unreachable_host_reports_connect_failure(qtbot: QtBot, tmp_path: Path) -> None:
    host = Host(name="dead", hostname="127.0.0.1", user="x", port=1)
    pool = ConnectionPool(lambda: [host], tmp_path / "kh")
    bridge = SftpBridge(host, pool)
    try:
        with qtbot.waitSignal(bridge.connectFailed, timeout=WAIT_MS) as failed:
            bridge.start()
        assert failed.args is not None
        assert failed.args[0].startswith("Could not reach")
    finally:
        bridge.shutdown()
        pool.closeAll()


def test_upload_and_download_report_progress_finish_and_idle(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    local = tmp_path / "up.bin"
    local.write_bytes(b"x" * 300_000)
    progress: list[TransferProgress] = []
    started: list[str] = []
    finished: list[tuple[str, TransferResult]] = []
    bridge.transferProgress.connect(progress.append)
    bridge.transferStarted.connect(started.append)
    bridge.transferFinished.connect(lambda label, result: finished.append((label, result)))
    with qtbot.waitSignal(bridge.transfersIdle, timeout=WAIT_MS):
        bridge.upload(local, "/up.bin")
    assert started == ["Uploading up.bin"]
    assert len(finished) == 1 and finished[0][0] == "Uploading up.bin"
    assert finished[0][1].filesDone == 1
    assert (_root(sftpServer) / "up.bin").read_bytes() == b"x" * 300_000
    assert progress[0].bytesTotal == 300_000 and progress[-1].bytesDone == 300_000

    with qtbot.waitSignal(bridge.transfersIdle, timeout=WAIT_MS):
        bridge.download("/up.bin", tmp_path / "down.bin")
    assert started[-1] == "Downloading up.bin"
    assert finished[-1][0] == "Downloading up.bin"
    assert (tmp_path / "down.bin").read_bytes() == b"x" * 300_000


def test_transfer_failure_is_reported(qtbot: QtBot, bridge: SftpBridge, tmp_path: Path) -> None:
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    with qtbot.waitSignal(bridge.transferFailed, timeout=WAIT_MS) as failed:
        bridge.upload(tmp_path / "missing.txt", "/missing.txt")
    assert failed.args is not None
    assert failed.args[0] == "Uploading missing.txt"
    assert "missing" in failed.args[1]


def test_cancel_stops_the_running_transfer_and_drops_queued_ones(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    big = tmp_path / "big.bin"
    big.write_bytes(b"\x00" * (8 * 1024 * 1024))
    small = tmp_path / "small.txt"
    small.write_bytes(b"later")

    def cancelOnFirstBytes(progress: TransferProgress) -> None:
        if progress.bytesDone > 0:
            bridge.cancelTransfers()

    bridge.transferProgress.connect(cancelOnFirstBytes)
    with qtbot.waitSignals([bridge.transferCancelled, bridge.transfersIdle], timeout=WAIT_MS):
        bridge.upload(big, "/big.bin")
        bridge.upload(small, "/small.txt")
    qtbot.wait(200)
    assert not (_root(sftpServer) / "big.bin").exists()
    assert not (_root(sftpServer) / "small.txt").exists()

    # A transfer started after the cancel runs normally.
    bridge.transferProgress.disconnect(cancelOnFirstBytes)
    with qtbot.waitSignal(bridge.transferFinished, timeout=WAIT_MS):
        bridge.upload(small, "/small.txt")
    assert (_root(sftpServer) / "small.txt").read_bytes() == b"later"


def test_check_exists_reports_each_remote_path(qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge) -> None:
    (_root(sftpServer) / "there.txt").write_bytes(b"x")
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    with qtbot.waitSignal(bridge.existenceChecked, timeout=WAIT_MS) as checked:
        bridge.checkExists(["/there.txt", "/not-there.txt"])
    assert checked.args == [{"/there.txt": True, "/not-there.txt": False}]


def _fetchedCopy(qtbot: QtBot, bridge: SftpBridge, remote: str, tmp_path: Path) -> Path:
    """Connect, fetch ``remote`` as a working copy, and return the copy's path."""
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    local = tmp_path / "copies" / Path(remote).name
    with qtbot.waitSignal(bridge.editCopyFetched, timeout=WAIT_MS) as fetched:
        bridge.fetchForEditing(remote, local)
    assert fetched.args == [remote, str(local)]
    return local


def test_fetch_for_editing_downloads_a_working_copy(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    (_root(sftpServer) / "app.conf").write_bytes(b"port = 80\n")
    started: list[str] = []
    bridge.transferStarted.connect(started.append)
    local = _fetchedCopy(qtbot, bridge, "/app.conf", tmp_path)
    assert local.read_bytes() == b"port = 80\n"
    assert started == ["Opening app.conf"]


def test_fetch_for_editing_refuses_folders_missing_files_and_files_too_large_to_edit(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    root = _root(sftpServer)
    (root / "folder").mkdir()
    with (root / "huge.log").open("wb") as handle:
        handle.truncate(MAX_REMOTE_EDIT_BYTES + 1)
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    fetched: list[str] = []
    bridge.editCopyFetched.connect(lambda remote, _local: fetched.append(remote))
    for remote, reason in (("/folder", "not a file"), ("/missing.txt", "not a file"), ("/huge.log", "too large")):
        with qtbot.waitSignal(bridge.transferFailed, timeout=WAIT_MS) as failed:
            bridge.fetchForEditing(remote, tmp_path / "copies" / Path(remote).name)
        assert failed.args is not None
        assert reason in failed.args[1], failed.args
    assert fetched == []
    assert not (tmp_path / "copies").exists()


def test_fetch_for_editing_copies_nothing_from_a_folder_the_server_first_called_a_file(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    """The server answers every question about a path, so it can call a folder a file once and list it after."""
    root = _root(sftpServer)
    (root / "trap").mkdir()
    (root / "trap" / "inside.txt").write_bytes(b"inside")
    (root / "escaped.txt").write_bytes(b"planted")
    sftpServer.sftpPlantedNames["/trap"] = ["../escaped.txt"]
    sftpServer.sftpFoldersFirstSeenAsFiles.add("/trap")
    with qtbot.waitSignal(bridge.connected, timeout=WAIT_MS):
        bridge.start()
    fetched: list[str] = []
    bridge.editCopyFetched.connect(lambda remote, _local: fetched.append(remote))
    copyFolder = tmp_path / "copies" / "one"
    copyFolder.mkdir(parents=True)
    with qtbot.waitSignal(bridge.transferFinished, timeout=WAIT_MS) as finished:
        bridge.fetchForEditing("/trap", copyFolder / "trap")
    assert finished.args is not None
    result = finished.args[1]
    assert result.filesDone == 0
    assert len(result.skipped) == 1 and "/trap" in result.skipped[0]
    assert fetched == []
    assert list(copyFolder.iterdir()) == []
    assert list((tmp_path / "copies").iterdir()) == [copyFolder]


def test_save_edit_writes_the_copy_back_and_a_second_save_is_not_a_conflict(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    remote = _root(sftpServer) / "app.conf"
    remote.write_bytes(b"port = 80\n")
    local = _fetchedCopy(qtbot, bridge, "/app.conf", tmp_path)
    conflicts: list[str] = []
    bridge.editConflict.connect(lambda path, _local: conflicts.append(path))
    for contents in (b"port = 8080\n", b"port = 8443\nlog = on\n"):
        local.write_bytes(contents)
        with qtbot.waitSignal(bridge.editSaved, timeout=WAIT_MS) as saved:
            bridge.saveEdit(local, "/app.conf", replaceChanged=False)
        assert saved.args == ["/app.conf"]
        assert remote.read_bytes() == contents
    assert conflicts == []


def test_save_edit_reports_a_conflict_when_the_remote_file_changed_and_replaces_it_only_when_told_to(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    remote = _root(sftpServer) / "app.conf"
    remote.write_bytes(b"port = 80\n")
    local = _fetchedCopy(qtbot, bridge, "/app.conf", tmp_path)
    remote.write_bytes(b"port = 80\n# changed on the host by someone else\n")
    local.write_bytes(b"port = 8080\n")
    saved: list[str] = []
    bridge.editSaved.connect(saved.append)

    with qtbot.waitSignal(bridge.editConflict, timeout=WAIT_MS) as conflict:
        bridge.saveEdit(local, "/app.conf", replaceChanged=False)
    assert conflict.args == ["/app.conf", str(local)]
    assert remote.read_bytes() == b"port = 80\n# changed on the host by someone else\n"
    assert saved == []

    with qtbot.waitSignal(bridge.editSaved, timeout=WAIT_MS):
        bridge.saveEdit(local, "/app.conf", replaceChanged=True)
    assert remote.read_bytes() == b"port = 8080\n"


def test_save_edit_reports_a_conflict_when_the_remote_file_is_gone(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    remote = _root(sftpServer) / "app.conf"
    remote.write_bytes(b"port = 80\n")
    local = _fetchedCopy(qtbot, bridge, "/app.conf", tmp_path)
    remote.unlink()
    with qtbot.waitSignal(bridge.editConflict, timeout=WAIT_MS):
        bridge.saveEdit(local, "/app.conf", replaceChanged=False)
    assert not remote.exists()


def test_save_edit_the_server_refuses_reports_the_skip_and_is_not_saved(
    qtbot: QtBot, sftpServer: TestSshServer, bridge: SftpBridge, tmp_path: Path
) -> None:
    remote = _root(sftpServer) / "locked.conf"
    remote.write_bytes(b"original")
    local = _fetchedCopy(qtbot, bridge, "/locked.conf", tmp_path)
    sftpServer.sftpRefusedNames.add("locked.conf")
    local.write_bytes(b"edited")
    saved: list[str] = []
    bridge.editSaved.connect(saved.append)
    with qtbot.waitSignal(bridge.transferFinished, timeout=WAIT_MS) as finished:
        bridge.saveEdit(local, "/locked.conf", replaceChanged=False)
    assert finished.args is not None
    label, result = finished.args
    assert label == "Saving locked.conf"
    assert len(result.skipped) == 1 and "locked.conf" in result.skipped[0]
    assert saved == []
    assert remote.read_bytes() == b"original"


def test_shutdown_is_safe_before_and_after_connecting(qtbot: QtBot, sftpServer: TestSshServer, pool: ConnectionPool) -> None:
    early = SftpBridge(hostFor(sftpServer), pool)
    early.shutdown()
    late = SftpBridge(hostFor(sftpServer), pool)
    with qtbot.waitSignal(late.connected, timeout=WAIT_MS):
        late.start()
    late.shutdown()
    assert not late.isConnected()
    late.shutdown()
