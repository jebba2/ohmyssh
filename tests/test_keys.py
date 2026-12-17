"""Tests for installing a public key into a host's authorized_keys."""

from __future__ import annotations

import getpass
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import paramiko

from ohmyssh.core.keys import (
    KeyInstallError,
    KeyType,
    _restrictToCurrentUser,
    buildInstallKeyCommand,
    defaultKeyComment,
    defaultKeyFileName,
    ensureSshDirectory,
    findPrivateKeys,
    generateKeyPair,
    installPublicKey,
    parseInstallOutput,
    readPublicKey,
)
from ohmyssh.core.ssh import SshClient, SshCredentials
from tests.sshserver import TEST_PASSWORD, TestSshServer, hostFor

ED25519_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGxkZXN0cmlwcGVkLWZha2Uta2V5LWJ5dGVzLWhlcmUx jeb@laptop"
RSA_KEY = "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQC7fakekeybytes jeb@desk"


def test_read_public_key_strips_whitespace(tmp_path: Path) -> None:
    path = tmp_path / "id_ed25519.pub"
    path.write_text(f"  {ED25519_KEY}\n\n")
    assert readPublicKey(path) == ED25519_KEY


def test_read_public_key_accepts_a_key_without_a_comment(tmp_path: Path) -> None:
    path = tmp_path / "id.pub"
    path.write_text("ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQC7fakekeybytes\n")
    assert readPublicKey(path) == "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQC7fakekeybytes"


@pytest.mark.parametrize(
    "contents, message",
    [
        ("", "is empty"),
        ("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----\n", "is a private key"),
        (f"{ED25519_KEY}\n{RSA_KEY}\n", "holds more than one line"),
        ("hello world\n", "does not look like an OpenSSH public key"),
        ("ssh-ed25519\n", "does not look like an OpenSSH public key"),
        ("ssh-ed25519 not*base64 comment\n", "does not look like an OpenSSH public key"),
    ],
)
def test_read_public_key_rejects_bad_files(tmp_path: Path, contents: str, message: str) -> None:
    path = tmp_path / "key.pub"
    path.write_text(contents)
    with pytest.raises(ValueError, match=message):
        readPublicKey(path)


def test_read_public_key_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="could not be read"):
        readPublicKey(tmp_path / "nope.pub")


def test_install_command_appends_once_and_fixes_permissions() -> None:
    command = buildInstallKeyCommand(ED25519_KEY)
    assert "mkdir -p ~/.ssh" in command
    assert "chmod 700 ~/.ssh" in command
    assert "chmod 600 ~/.ssh/authorized_keys" in command
    # The lookup ignores the comment so a renamed copy of the same key is not added twice.
    assert "grep -qF 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGxkZXN0cmlwcGVkLWZha2Uta2V5LWJ5dGVzLWhlcmUx'" in command
    assert f"'{ED25519_KEY}'" in command
    # The markers are assembled by the shell, so a server echoing the command cannot fake success.
    assert "OHMYSSH:INSTALLED" not in command
    assert "OHMYSSH:PRESENT" not in command
    assert "echo OHMYSSH''" in command


def test_install_command_quotes_single_quotes_in_comments() -> None:
    command = buildInstallKeyCommand("ssh-rsa AAAAB3Nza jeb's key")
    assert "'ssh-rsa AAAAB3Nza jeb'\\''s key'" in command


def test_parse_install_output() -> None:
    assert parseInstallOutput("OHMYSSH:INSTALLED\n") is True
    assert parseInstallOutput("some noise\nOHMYSSH:PRESENT\n") is False
    with pytest.raises(KeyInstallError, match="Permission denied"):
        parseInstallOutput("bash: /home/x/.ssh/authorized_keys: Permission denied\n")
    with pytest.raises(KeyInstallError, match="no output"):
        parseInstallOutput("")


def _workingBash() -> str | None:
    """A bash that can run a command, or None.

    On Windows the first bash on PATH is the WSL launcher, which fails when no
    Linux distribution is installed, so the bash that ships with Git is tried too.
    """
    candidates = [shutil.which("bash")]
    git = shutil.which("git")
    if os.name == "nt" and git is not None:
        candidates.append(str(Path(git).parent.parent / "bin" / "bash.exe"))
    for candidate in candidates:
        if candidate is None or not Path(candidate).exists():
            continue
        if subprocess.run([candidate, "-c", "exit 0"], capture_output=True, check=False).returncode == 0:
            return candidate
    return None


BASH = _workingBash()
needsBash = pytest.mark.skipif(BASH is None, reason="needs a working POSIX shell to run the command")


@needsBash
def test_install_command_keeps_an_existing_key_whole_when_the_file_lacks_a_final_newline(tmp_path: Path) -> None:
    environment = {**os.environ, "HOME": str(tmp_path)}
    bash = BASH
    assert bash is not None
    authorized = tmp_path / ".ssh" / "authorized_keys"
    authorized.parent.mkdir()
    authorized.write_bytes(b"ssh-rsa AAAAB3OLDKEY")  # no comment and no trailing newline
    completed = subprocess.run(
        [bash, "-c", buildInstallKeyCommand(ED25519_KEY)], capture_output=True, text=True, env=environment, check=False
    )
    assert parseInstallOutput(completed.stdout + completed.stderr) is True
    assert authorized.read_bytes() == b"ssh-rsa AAAAB3OLDKEY\n" + ED25519_KEY.encode() + b"\n"
    # An empty file does not gain a blank first line.
    authorized.write_bytes(b"")
    subprocess.run([bash, "-c", buildInstallKeyCommand(RSA_KEY)], capture_output=True, text=True, env=environment, check=False)
    assert authorized.read_bytes() == RSA_KEY.encode() + b"\n"


@needsBash
def test_install_command_runs_idempotently_in_a_real_shell(tmp_path: Path) -> None:
    environment = {**os.environ, "HOME": str(tmp_path)}
    bash = BASH
    assert bash is not None

    def run(key: str) -> str:
        completed = subprocess.run(
            [bash, "-c", buildInstallKeyCommand(key)], capture_output=True, text=True, env=environment, check=False
        )
        return completed.stdout + completed.stderr

    assert parseInstallOutput(run(ED25519_KEY)) is True
    assert parseInstallOutput(run(ED25519_KEY)) is False
    sameKeyNewComment = ED25519_KEY.rsplit(" ", 1)[0] + " renamed"
    assert parseInstallOutput(run(sameKeyNewComment)) is False
    assert parseInstallOutput(run(RSA_KEY)) is True
    authorized = (tmp_path / ".ssh" / "authorized_keys").read_text()
    assert authorized == f"{ED25519_KEY}\n{RSA_KEY}\n"


def test_install_public_key_over_ssh(sshServer: TestSshServer, tmp_path: Path) -> None:
    sshServer.execOutput = lambda command: "OHMYSSH:INSTALLED\n" if "authorized_keys" in command else ""
    client = SshClient(
        hostFor(sshServer), credentials=SshCredentials(password=TEST_PASSWORD), knownHostsPath=tmp_path / "kh"
    )
    client.connect()
    try:
        assert installPublicKey(client, ED25519_KEY) is True
        assert sshServer.commands == [buildInstallKeyCommand(ED25519_KEY)]
    finally:
        client.close()


def test_install_public_key_reports_unexpected_output(sshServer: TestSshServer, tmp_path: Path) -> None:
    client = SshClient(
        hostFor(sshServer), credentials=SshCredentials(password=TEST_PASSWORD), knownHostsPath=tmp_path / "kh"
    )
    client.connect()
    try:
        with pytest.raises(KeyInstallError, match="you ran:"):
            installPublicKey(client, ED25519_KEY)
    finally:
        client.close()


def test_generate_ed25519_key_pair(tmp_path: Path) -> None:
    privatePath = tmp_path / "id_ed25519"
    publicPath = generateKeyPair(privatePath, KeyType.ED25519, "jeb@laptop", passphrase=None)
    assert publicPath == tmp_path / "id_ed25519.pub"
    publicLine = readPublicKey(publicPath)
    assert publicLine.startswith("ssh-ed25519 ")
    assert publicLine.endswith(" jeb@laptop")
    loaded = paramiko.Ed25519Key.from_private_key_file(str(privatePath))
    assert publicLine.split()[1] == loaded.get_base64()
    if os.name != "nt":
        assert (privatePath.stat().st_mode & 0o777) == 0o600


def test_generate_rsa_key_pair(tmp_path: Path) -> None:
    privatePath = tmp_path / "id_rsa"
    publicPath = generateKeyPair(privatePath, KeyType.RSA, "jeb@laptop", passphrase=None)
    loaded = paramiko.RSAKey.from_private_key_file(str(privatePath))
    assert loaded.get_bits() == 4096
    assert readPublicKey(publicPath).split()[1] == loaded.get_base64()


def test_generate_with_passphrase_encrypts_the_private_key(tmp_path: Path) -> None:
    privatePath = tmp_path / "locked"
    generateKeyPair(privatePath, KeyType.ED25519, "c", passphrase="open sesame")
    with pytest.raises(paramiko.PasswordRequiredException):
        paramiko.Ed25519Key.from_private_key_file(str(privatePath))
    loaded = paramiko.Ed25519Key.from_private_key_file(str(privatePath), password="open sesame")
    assert readPublicKey(privatePath.with_suffix(".pub")).split()[1] == loaded.get_base64()


def test_generate_creates_the_directory_and_never_overwrites(tmp_path: Path) -> None:
    privatePath = tmp_path / "new" / "dir" / "id_ed25519"
    generateKeyPair(privatePath, KeyType.ED25519, "c", passphrase=None)
    assert privatePath.is_file()
    with pytest.raises(FileExistsError, match="already exists"):
        generateKeyPair(privatePath, KeyType.ED25519, "c", passphrase=None)
    other = tmp_path / "other"
    other.with_suffix(".pub").write_text("taken\n")
    with pytest.raises(FileExistsError, match="already exists"):
        generateKeyPair(other, KeyType.ED25519, "c", passphrase=None)
    assert not other.exists()


def test_generate_rejects_a_comment_with_a_newline(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="single line"):
        generateKeyPair(tmp_path / "k", KeyType.ED25519, "two\nlines", passphrase=None)


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs OpenSSH's ssh-keygen")
def test_generated_key_is_readable_by_openssh(tmp_path: Path) -> None:
    privatePath = tmp_path / "id_ed25519"
    publicPath = generateKeyPair(privatePath, KeyType.ED25519, "jeb@laptop", passphrase=None)
    keygen = shutil.which("ssh-keygen")
    assert keygen is not None
    completed = subprocess.run([keygen, "-y", "-f", str(privatePath)], capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.split()[:2] == readPublicKey(publicPath).split()[:2]


@pytest.mark.skipif(os.name != "nt", reason="only Windows keeps permissions in an access control list")
def test_generated_private_key_is_open_to_the_current_user_only_on_windows(tmp_path: Path) -> None:
    """A file mode does nothing on Windows, where a new file takes on whoever its folder lets in."""
    privatePath = tmp_path / "id_ed25519"
    generateKeyPair(privatePath, KeyType.ED25519, "jeb@laptop", passphrase=None)
    _assertOnlyTheCurrentUserIsLetIn(privatePath)


def _assertOnlyTheCurrentUserIsLetIn(path: Path) -> None:
    listing = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True).stdout
    grants = [line.replace(str(path), "").strip() for line in listing.splitlines() if ":(" in line]
    assert len(grants) == 1, listing
    assert grants[0].lower().endswith(f"\\{getpass.getuser().lower()}:(f)"), listing


@pytest.mark.skipif(os.name != "nt", reason="only Windows keeps permissions in an access control list")
def test_restricting_a_file_also_drops_entries_it_was_given_directly(tmp_path: Path) -> None:
    """Some Windows setups put SYSTEM, Administrators, and OWNER RIGHTS on a new private file itself.

    Entries of the file's own are not taken from its folder, so dropping what
    the folder passed down leaves them. S-1-5-18 is SYSTEM and S-1-3-4 is
    OWNER RIGHTS.
    """
    path = tmp_path / "id_ed25519"
    path.write_bytes(b"")
    subprocess.run(["icacls", str(path), "/grant", "*S-1-5-18:F", "*S-1-3-4:F"], capture_output=True, check=True)
    _restrictToCurrentUser(path)
    _assertOnlyTheCurrentUserIsLetIn(path)


def test_generated_key_logs_in(hostKey: paramiko.PKey, tmp_path: Path) -> None:
    privatePath = tmp_path / "id_ed25519"
    generateKeyPair(privatePath, KeyType.ED25519, "c", passphrase="pass")
    accepted = paramiko.Ed25519Key.from_private_key_file(str(privatePath), password="pass")
    server = TestSshServer(hostKey, acceptedKey=accepted)
    server.start()
    try:
        host = hostFor(server, identityFile=privatePath)
        client = SshClient(host, credentials=SshCredentials(passphrase="pass"), knownHostsPath=tmp_path / "kh")
        client.connect()
        try:
            assert ("publickey", host.user or "") in server.authAttempts
        finally:
            client.close()
    finally:
        server.stop()


def test_default_key_names_and_comment() -> None:
    assert defaultKeyFileName(KeyType.ED25519) == "id_ed25519"
    assert defaultKeyFileName(KeyType.RSA) == "id_rsa"
    comment = defaultKeyComment()
    assert "@" in comment and "\n" not in comment


def test_find_private_keys_lists_keys_that_have_a_public_half(tmp_path: Path) -> None:
    sshDir = tmp_path / ".ssh"
    sshDir.mkdir()
    for name in ("id_ed25519", "work_key"):
        (sshDir / name).write_bytes(b"private")
        (sshDir / f"{name}.pub").write_bytes(b"public")
    (sshDir / "lonely.pub").write_bytes(b"public without private")
    (sshDir / "known_hosts").write_bytes(b"")
    (sshDir / "config").write_bytes(b"")
    assert findPrivateKeys(sshDir) == [sshDir / "id_ed25519", sshDir / "work_key"]
    assert findPrivateKeys(tmp_path / "missing") == []
    (sshDir / "id_rsa").write_bytes(b"private key without a .pub, still a key")
    assert sshDir / "id_rsa" in findPrivateKeys(sshDir)


def test_ensure_ssh_directory_creates_it_once(tmp_path: Path) -> None:
    sshDir = tmp_path / ".ssh"
    assert ensureSshDirectory(sshDir) == sshDir
    assert sshDir.is_dir()
    if os.name != "nt":
        assert sshDir.stat().st_mode & 0o777 == 0o700
    (sshDir / "keep").write_bytes(b"x")
    ensureSshDirectory(sshDir)
    assert (sshDir / "keep").exists()
