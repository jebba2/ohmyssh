"""Tests for the SFTP session and local listing against the in-process SFTP server."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from ohmyssh.core.sftp import (
    FileEntry,
    SftpError,
    SftpSession,
    TransferCancelled,
    TransferProgress,
    isPlainFileName,
    listLocalDir,
    localRoots,
    removeLocal,
    renameLocal,
)
from ohmyssh.core.ssh import SshClient, SshCredentials
from tests.sshserver import TEST_PASSWORD, TestSshServer, hostFor


def _root(server: TestSshServer) -> Path:
    assert server.sftpRoot is not None
    return server.sftpRoot


@pytest.fixture
def session(sftpServer: TestSshServer, tmp_path: Path) -> Iterator[SftpSession]:
    client = SshClient(
        hostFor(sftpServer), credentials=SshCredentials(password=TEST_PASSWORD), knownHostsPath=tmp_path / "kh"
    )
    client.connect()
    sftp = SftpSession(client)
    yield sftp
    sftp.close()
    client.close()


def _never() -> threading.Event:
    return threading.Event()


def _ignoreProgress(_: TransferProgress) -> None:
    pass


# Local listing


def test_list_local_dir_sorts_folders_first_then_names(tmp_path: Path) -> None:
    (tmp_path / "b.txt").write_bytes(b"12345")
    (tmp_path / "A.txt").write_bytes(b"")
    (tmp_path / "zdir").mkdir()
    (tmp_path / "Adir").mkdir()
    (tmp_path / ".hidden").write_bytes(b"x")
    entries = listLocalDir(tmp_path)
    assert [entry.name for entry in entries] == ["Adir", "zdir", ".hidden", "A.txt", "b.txt"]
    byName = {entry.name: entry for entry in entries}
    assert byName["b.txt"].size == 5
    assert byName["b.txt"].path == str(tmp_path / "b.txt")
    assert not byName["b.txt"].isDir
    assert byName["Adir"].isDir
    assert byName["b.txt"].modified is not None


def test_list_local_dir_missing_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        listLocalDir(tmp_path / "missing")


def test_rename_local_refuses_to_replace_an_existing_path(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(b"a")
    (tmp_path / "b.txt").write_bytes(b"b")
    with pytest.raises(FileExistsError):
        renameLocal(tmp_path / "a.txt", tmp_path / "b.txt")
    assert (tmp_path / "a.txt").read_bytes() == b"a" and (tmp_path / "b.txt").read_bytes() == b"b"
    renameLocal(tmp_path / "a.txt", tmp_path / "c.txt")
    assert (tmp_path / "c.txt").read_bytes() == b"a" and not (tmp_path / "a.txt").exists()


def test_remove_local_deletes_files_and_empty_folders_only(tmp_path: Path) -> None:
    (tmp_path / "file.txt").write_bytes(b"x")
    (tmp_path / "empty").mkdir()
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "inside.txt").write_bytes(b"x")
    removeLocal(tmp_path / "file.txt")
    removeLocal(tmp_path / "empty")
    assert not (tmp_path / "file.txt").exists() and not (tmp_path / "empty").exists()
    with pytest.raises(OSError):
        removeLocal(tmp_path / "full")
    assert (tmp_path / "full" / "inside.txt").exists()


def test_remove_local_unlinks_a_symlink_to_a_folder_and_keeps_the_folder(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    try:
        os.symlink(tmp_path / "real", tmp_path / "link")
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    removeLocal(tmp_path / "link")
    assert not (tmp_path / "link").is_symlink() and (tmp_path / "real").is_dir()


def test_local_roots() -> None:
    roots = localRoots()
    if os.name == "nt":
        assert roots and all(root.endswith(":\\") for root in roots)
    else:
        assert roots == ["/"]


# Remote browsing


def test_home_and_list_remote(sftpServer: TestSshServer, session: SftpSession) -> None:
    root = _root(sftpServer)
    (root / "docs").mkdir()
    (root / "docs" / "a.txt").write_bytes(b"hello")
    (root / "b.bin").write_bytes(b"\x00" * 10)
    assert session.home() == "/"
    assert [entry.name for entry in session.listDir("/")] == ["docs", "b.bin"]
    entries = session.listDir("/docs")
    assert entries == [
        FileEntry(
            name="a.txt", path="/docs/a.txt", size=5, isDir=False,
            modified=entries[0].modified, permissions=entries[0].permissions,
        )
    ]
    assert entries[0].modified is not None
    assert entries[0].permissions is not None


def test_list_remote_follows_symlinks(sftpServer: TestSshServer, session: SftpSession) -> None:
    root = _root(sftpServer)
    (root / "real").mkdir()
    (root / "real" / "inside.txt").write_bytes(b"inside")
    (root / "file.txt").write_bytes(b"12345")
    try:
        os.symlink(root / "real", root / "linkdir")
        os.symlink(root / "file.txt", root / "linkfile")
        os.symlink(root / "gone", root / "dangling")
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    byName = {entry.name: entry for entry in session.listDir("/")}
    assert byName["linkdir"].isDir and byName["linkdir"].size == 0
    assert not byName["linkfile"].isDir and byName["linkfile"].size == 5
    assert "dangling" in byName and not byName["dangling"].isDir
    assert [entry.name for entry in session.listDir("/")][:2] == ["linkdir", "real"]
    assert [entry.name for entry in session.listDir("/linkdir")] == ["inside.txt"]


def test_stat_remote(sftpServer: TestSshServer, session: SftpSession) -> None:
    (_root(sftpServer) / "docs").mkdir()
    folder = session.stat("/docs")
    assert folder is not None and folder.isDir and folder.name == "docs"
    assert session.stat("/nope") is None


def test_mkdir_rename_remove(sftpServer: TestSshServer, session: SftpSession) -> None:
    root = _root(sftpServer)
    session.mkdir("/new")
    assert (root / "new").is_dir()
    session.rename("/new", "/renamed")
    assert (root / "renamed").is_dir() and not (root / "new").exists()
    (root / "renamed" / "file.txt").write_bytes(b"x")
    with pytest.raises(SftpError):
        session.remove("/renamed")
    session.remove("/renamed/file.txt")
    session.remove("/renamed")
    assert not (root / "renamed").exists()


def test_remote_errors_are_sftp_errors(sftpServer: TestSshServer, session: SftpSession) -> None:
    with pytest.raises(SftpError, match="/missing"):
        session.listDir("/missing")
    (_root(sftpServer) / "taken").mkdir()
    with pytest.raises(SftpError, match="/taken"):
        session.mkdir("/taken")


# Transfers


def test_upload_and_download_a_file(sftpServer: TestSshServer, session: SftpSession, tmp_path: Path) -> None:
    payload = os.urandom(100_000)
    local = tmp_path / "up.bin"
    local.write_bytes(payload)
    result = session.upload(local, "/up.bin", _ignoreProgress, _never())
    assert (_root(sftpServer) / "up.bin").read_bytes() == payload
    assert (result.filesDone, result.bytesDone, result.skipped) == (1, len(payload), [])

    target = tmp_path / "down.bin"
    result = session.download("/up.bin", target, _ignoreProgress, _never())
    assert target.read_bytes() == payload
    assert (result.filesDone, result.bytesDone) == (1, len(payload))


def test_upload_folder_recursively_merging_into_an_existing_one(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    source = tmp_path / "dir"
    (source / "sub").mkdir(parents=True)
    (source / "a.txt").write_bytes(b"a")
    (source / "sub" / "b.txt").write_bytes(b"bb")
    remote = _root(sftpServer) / "dir"
    remote.mkdir()
    (remote / "existing.txt").write_bytes(b"keep")

    result = session.upload(source, "/dir", _ignoreProgress, _never())
    assert (remote / "a.txt").read_bytes() == b"a"
    assert (remote / "sub" / "b.txt").read_bytes() == b"bb"
    assert (remote / "existing.txt").read_bytes() == b"keep"
    assert (result.filesDone, result.bytesDone, result.skipped) == (2, 3, [])


def test_download_folder_recursively(sftpServer: TestSshServer, session: SftpSession, tmp_path: Path) -> None:
    root = _root(sftpServer)
    (root / "tree" / "deep").mkdir(parents=True)
    (root / "tree" / "one.txt").write_bytes(b"1")
    (root / "tree" / "deep" / "two.txt").write_bytes(b"22")
    target = tmp_path / "local" / "tree"
    result = session.download("/tree", target, _ignoreProgress, _never())
    assert (target / "one.txt").read_bytes() == b"1"
    assert (target / "deep" / "two.txt").read_bytes() == b"22"
    assert result.filesDone == 2


def test_upload_replaces_an_existing_file(sftpServer: TestSshServer, session: SftpSession, tmp_path: Path) -> None:
    remote = _root(sftpServer) / "f.txt"
    remote.write_bytes(b"old content that is longer")
    local = tmp_path / "f.txt"
    local.write_bytes(b"new")
    session.upload(local, "/f.txt", _ignoreProgress, _never())
    assert remote.read_bytes() == b"new"


def test_progress_reports_totals_and_current_file(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    source = tmp_path / "batch"
    source.mkdir()
    for name, size in (("a", 1000), ("b", 2000), ("c", 3000)):
        (source / name).write_bytes(b"x" * size)
    reports: list[TransferProgress] = []
    session.upload(source, "/batch", reports.append, _never())
    assert reports[0].bytesTotal == 6000
    assert reports[0].filesTotal == 3
    assert reports[-1].bytesDone == 6000
    assert reports[-1].filesDone == 3
    assert {report.currentFile for report in reports} >= {"a", "b", "c"}
    assert all(report.bytesDone <= report.bytesTotal for report in reports)


def test_cancel_stops_the_transfer_and_removes_the_partial_file(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    local = tmp_path / "big.bin"
    local.write_bytes(os.urandom(5 * 1024 * 1024))
    cancel = threading.Event()
    seen: list[TransferProgress] = []

    def cancelAfterFirstChunk(progress: TransferProgress) -> None:
        seen.append(progress)
        if progress.bytesDone > 0:
            cancel.set()

    with pytest.raises(TransferCancelled):
        session.upload(local, "/big.bin", cancelAfterFirstChunk, cancel)
    assert seen[-1].bytesDone < seen[-1].bytesTotal
    assert not (_root(sftpServer) / "big.bin").exists()

    (_root(sftpServer) / "big.bin").write_bytes(os.urandom(5 * 1024 * 1024))
    cancel.clear()
    seen.clear()
    with pytest.raises(TransferCancelled):
        session.download("/big.bin", tmp_path / "partial.bin", cancelAfterFirstChunk, cancel)
    assert not (tmp_path / "partial.bin").exists()


def test_refused_files_are_skipped_and_the_rest_transferred(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    sftpServer.sftpRefusedNames.add("secret.txt")
    source = tmp_path / "mixed"
    source.mkdir()
    (source / "ok.txt").write_bytes(b"ok")
    (source / "secret.txt").write_bytes(b"shh")
    result = session.upload(source, "/mixed", _ignoreProgress, _never())
    assert (_root(sftpServer) / "mixed" / "ok.txt").read_bytes() == b"ok"
    assert not (_root(sftpServer) / "mixed" / "secret.txt").exists()
    assert result.filesDone == 1
    assert len(result.skipped) == 1 and "secret.txt" in result.skipped[0]

    (_root(sftpServer) / "mixed" / "secret.txt").write_bytes(b"shh")
    result = session.download("/mixed", tmp_path / "got", _ignoreProgress, _never())
    assert (tmp_path / "got" / "ok.txt").read_bytes() == b"ok"
    assert not (tmp_path / "got" / "secret.txt").exists()
    assert result.filesDone == 1 and "secret.txt" in result.skipped[0]


def test_upload_skips_symlinks_inside_a_folder(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    source = tmp_path / "links"
    source.mkdir()
    (source / "real.txt").write_bytes(b"real")
    try:
        os.symlink(source / "real.txt", source / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    result = session.upload(source, "/links", _ignoreProgress, _never())
    assert (_root(sftpServer) / "links" / "real.txt").exists()
    assert not (_root(sftpServer) / "links" / "link.txt").exists()
    assert result.filesDone == 1 and "link.txt" in result.skipped[0]


@pytest.mark.skipif(os.name == "nt", reason="permission bits are not meaningful on Windows")
def test_transfers_preserve_permission_bits(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    local = tmp_path / "run.sh"
    local.write_bytes(b"#!/bin/sh\n")
    local.chmod(0o750)
    session.upload(local, "/run.sh", _ignoreProgress, _never())
    assert (_root(sftpServer) / "run.sh").stat().st_mode & 0o777 == 0o750
    session.download("/run.sh", tmp_path / "back.sh", _ignoreProgress, _never())
    assert (tmp_path / "back.sh").stat().st_mode & 0o777 == 0o750


@pytest.mark.skipif(os.name != "nt", reason="only Windows reports modes that say nothing about who may use a file")
def test_upload_from_windows_leaves_permissions_to_the_server(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    """Windows calls every file 666 and every folder 777; copying that across would open them to everyone on the host."""
    source = tmp_path / "site"
    source.mkdir()
    (source / "index.html").write_bytes(b"<p>hi</p>")
    result = session.upload(source, "/site", _ignoreProgress, _never())
    assert result.filesDone == 1
    assert (_root(sftpServer) / "site" / "index.html").read_bytes() == b"<p>hi</p>"
    assert sftpServer.sftpModeChanges == []


def test_a_transfer_that_never_starts_writing_leaves_the_file_already_at_the_destination(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    """Clearing up a half-written file must not remove a file the transfer never touched."""
    sftpServer.sftpRefusedNames.add("secret.txt")
    remote = _root(sftpServer) / "secret.txt"
    remote.write_bytes(b"the copy on the server")
    local = tmp_path / "secret.txt"
    local.write_bytes(b"the copy on this computer")

    result = session.upload(local, "/secret.txt", _ignoreProgress, _never())
    assert result.filesDone == 0 and "secret.txt" in result.skipped[0]
    assert remote.read_bytes() == b"the copy on the server"

    result = session.download("/secret.txt", local, _ignoreProgress, _never())
    assert result.filesDone == 0 and "secret.txt" in result.skipped[0]
    assert local.read_bytes() == b"the copy on this computer"


# Names chosen by the server


@pytest.mark.parametrize("name", ["notes.txt", ".bashrc", "my file (2).txt", "...", "über.txt"])
def test_ordinary_names_are_plain_file_names(name: str) -> None:
    assert isPlainFileName(name, windows=False)
    assert isPlainFileName(name, windows=True)


@pytest.mark.parametrize("name", ["", ".", "..", "../escaped.txt", "sub/inner.txt", "/etc/passwd", "a\x00b"])
def test_names_that_lead_out_of_their_folder_are_not_plain_file_names(name: str) -> None:
    assert not isPlainFileName(name, windows=False)
    assert not isPlainFileName(name, windows=True)


@pytest.mark.parametrize("name", ["..\\escaped.txt", "sub\\inner.txt", "C:\\Windows\\win.ini", "C:win.ini", "notes.txt:hidden"])
def test_backslashes_and_colons_are_plain_everywhere_but_windows(name: str) -> None:
    """On Windows a backslash separates folders and a colon names a drive or a hidden stream of a file."""
    assert isPlainFileName(name, windows=False)
    assert not isPlainFileName(name, windows=True)


def test_download_skips_a_listed_name_that_would_land_outside_the_destination(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    """A folder listing comes from the server, which can report any name it likes for a file."""
    root = _root(sftpServer)
    (root / "tree").mkdir()
    (root / "tree" / "one.txt").write_bytes(b"1")
    (root / "escaped.txt").write_bytes(b"planted")
    sftpServer.sftpPlantedNames["/tree"] = ["../escaped.txt"]
    target = tmp_path / "local" / "tree"
    result = session.download("/tree", target, _ignoreProgress, _never())
    assert (target / "one.txt").read_bytes() == b"1"
    assert not (tmp_path / "local" / "escaped.txt").exists()
    assert result.filesDone == 1
    assert len(result.skipped) == 1 and "../escaped.txt" in result.skipped[0]


def test_fetch_file_copies_one_file_without_its_permissions(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    remote = _root(sftpServer) / "run.sh"
    remote.write_bytes(b"#!/bin/sh\n")
    remote.chmod(0o777)
    plain = tmp_path / "plain.txt"
    plain.write_bytes(b"made here")
    local = tmp_path / "copy.sh"
    reports: list[TransferProgress] = []
    result = session.fetchFile("/run.sh", local, 10, reports.append, _never())
    assert local.read_bytes() == b"#!/bin/sh\n"
    assert (result.filesDone, result.bytesDone, result.skipped) == (1, 10, [])
    assert reports[-1].bytesDone == 10
    assert local.stat().st_mode == plain.stat().st_mode


def test_fetch_file_of_a_folder_copies_nothing(sftpServer: TestSshServer, session: SftpSession, tmp_path: Path) -> None:
    """Unlike a download, a fetch never lists a folder, so nothing inside one can be copied."""
    root = _root(sftpServer)
    (root / "tree").mkdir()
    (root / "tree" / "one.txt").write_bytes(b"1")
    local = tmp_path / "copies" / "tree"
    result = session.fetchFile("/tree", local, 16, _ignoreProgress, _never())
    assert result.filesDone == 0
    assert len(result.skipped) == 1 and "/tree" in result.skipped[0]
    assert list(local.parent.iterdir()) == []


# Saving an edited copy


def test_stat_for_transfer_describes_a_path_like_stat(sftpServer: TestSshServer, session: SftpSession) -> None:
    (_root(sftpServer) / "notes.txt").write_bytes(b"12345")
    entry = session.statForTransfer("/notes.txt")
    assert entry is not None
    assert (entry.name, entry.path, entry.size, entry.isDir) == ("notes.txt", "/notes.txt", 5, False)
    assert entry == session.stat("/notes.txt")
    assert session.statForTransfer("/nope") is None


def test_save_over_replaces_the_contents_and_leaves_the_permissions_alone(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    """An upload copies the local file's mode across; a save must not, or a key file edited from Windows turns world-writable."""
    remote = _root(sftpServer) / "authorized_keys"
    remote.write_bytes(b"old content that is longer")
    local = tmp_path / "authorized_keys"
    local.write_bytes(b"new")
    reports: list[TransferProgress] = []
    result = session.saveOver(local, "/authorized_keys", reports.append, _never())
    assert remote.read_bytes() == b"new"
    assert (result.filesDone, result.bytesDone, result.skipped) == (1, 3, [])
    assert reports[-1].bytesDone == 3
    assert sftpServer.sftpModeChanges == []


def test_save_over_that_the_server_refuses_leaves_the_remote_file_as_it_was(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    sftpServer.sftpRefusedNames.add("locked.conf")
    remote = _root(sftpServer) / "locked.conf"
    remote.write_bytes(b"original")
    local = tmp_path / "locked.conf"
    local.write_bytes(b"edited")
    result = session.saveOver(local, "/locked.conf", _ignoreProgress, _never())
    assert remote.read_bytes() == b"original"
    assert result.filesDone == 0
    assert len(result.skipped) == 1 and "locked.conf" in result.skipped[0]


def test_save_over_that_is_cancelled_does_not_remove_the_remote_file(
    sftpServer: TestSshServer, session: SftpSession, tmp_path: Path
) -> None:
    remote = _root(sftpServer) / "big.log"
    remote.write_bytes(b"original")
    local = tmp_path / "big.log"
    local.write_bytes(os.urandom(5 * 1024 * 1024))
    cancel = threading.Event()

    def cancelAfterFirstChunk(progress: TransferProgress) -> None:
        if progress.bytesDone > 0:
            cancel.set()

    with pytest.raises(TransferCancelled):
        session.saveOver(local, "/big.log", cancelAfterFirstChunk, cancel)
    assert remote.exists()


def test_save_over_of_a_missing_source_is_an_error(session: SftpSession, tmp_path: Path) -> None:
    with pytest.raises(SftpError, match="missing"):
        session.saveOver(tmp_path / "missing", "/x", _ignoreProgress, _never())


def test_upload_of_a_missing_source_is_an_error(session: SftpSession, tmp_path: Path) -> None:
    with pytest.raises(SftpError, match="missing"):
        session.upload(tmp_path / "missing", "/x", _ignoreProgress, _never())
