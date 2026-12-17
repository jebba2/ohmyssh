"""SSH key pairs: generating them locally and installing public keys on hosts.

Installing is the ``ssh-copy-id`` idea over an existing connection: the key
line is appended once, never overwriting the file, and the directory and
file permissions are tightened to what sshd insists on. The private key
never leaves this machine.

Generation writes OpenSSH-format files, so ``ssh`` and ``ssh-keygen`` read
them as their own. Existing files are never overwritten.
"""

from __future__ import annotations

import csv
import getpass
import os
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa

from ohmyssh.core.ssh import SshClient

INSTALLED_MARKER = "OHMYSSH:INSTALLED"
PRESENT_MARKER = "OHMYSSH:PRESENT"
RSA_BITS = 4096
PRIVATE_KEY_MODE = 0o600
PUBLIC_KEY_MODE = 0o644
KEY_DIR_MODE = 0o700

_KEY_TYPE_PATTERN = re.compile(r"^(sk-)?(ssh|ecdsa)-[A-Za-z0-9@.\-]+$")
_BASE64_PATTERN = re.compile(r"^[A-Za-z0-9+/]+=*$")


class KeyInstallError(Exception):
    """The server did not confirm that the key was installed."""


class KeyType(Enum):
    """Key algorithms we can generate. Ed25519 is the modern default; RSA for old servers."""

    ED25519 = "ed25519"
    RSA = "rsa"


@dataclass(frozen=True)
class KeyGenerateRequest:
    """Everything ``generateKeyPair`` needs, as collected from the user."""

    privatePath: Path
    keyType: KeyType
    comment: str
    passphrase: str | None


# Private key names ssh tries on its own, recognised even without a .pub beside them.
DEFAULT_PRIVATE_KEY_NAMES = frozenset({"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"})


def findPrivateKeys(sshDir: Path) -> list[Path]:
    """Private keys in ``sshDir``: files with a ``.pub`` beside them, or with a default key name."""
    if not sshDir.is_dir():
        return []
    keys = [
        path
        for path in sshDir.iterdir()
        if path.is_file()
        and path.suffix != ".pub"
        and (path.with_name(path.name + ".pub").exists() or path.name in DEFAULT_PRIVATE_KEY_NAMES)
    ]
    return sorted(keys)


def ensureSshDirectory(sshDir: Path) -> Path:
    """Create ``sshDir`` private to the user if it does not exist; returns it."""
    sshDir.mkdir(parents=True, exist_ok=True, mode=KEY_DIR_MODE)
    return sshDir


def defaultKeyFileName(keyType: KeyType) -> str:
    """The file name ``ssh`` looks for by default: ``id_ed25519`` or ``id_rsa``."""
    return f"id_{keyType.value}"


def defaultKeyComment() -> str:
    """``user@machine``, as ssh-keygen would write it."""
    return f"{getpass.getuser()}@{socket.gethostname()}"


def _newPrivateKey(keyType: KeyType) -> ed25519.Ed25519PrivateKey | rsa.RSAPrivateKey:
    if keyType == KeyType.RSA:
        return rsa.generate_private_key(public_exponent=65537, key_size=RSA_BITS)
    return ed25519.Ed25519PrivateKey.generate()


def _windowsSystemProgram(name: str) -> str:
    """Full path of a program in the Windows system folder, so a same-named file elsewhere never runs."""
    return str(Path(os.environ["SystemRoot"]) / "System32" / name)


def _restrictToCurrentUser(path: Path) -> None:
    """Let only the current user into ``path`` on Windows; elsewhere the file mode already does.

    Windows ignores file modes. A new file takes on whoever its folder lets in,
    and OpenSSH refuses a private key that anyone but its owner can reach. This
    drops every entry the file has and grants the current user full control.
    Raises OSError if Windows refuses.
    """
    if sys.platform != "win32":
        return
    icacls = _windowsSystemProgram("icacls.exe")
    try:
        identity = subprocess.run(
            [_windowsSystemProgram("whoami.exe"), "/user", "/fo", "csv", "/nh"],
            capture_output=True, text=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        userSid = next(csv.reader([identity.stdout]))[1]
        # The reset swaps entries of the file's own for the folder's, which the second step
        # can then drop. Some systems create the file with entries of its own, and dropping
        # what came from the folder would leave those in place.
        for arguments in (["/reset"], ["/inheritance:r", "/grant:r", f"*{userSid}:F"]):
            subprocess.run(
                [icacls, str(path), *arguments],
                capture_output=True, text=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
            )
    except (subprocess.CalledProcessError, IndexError, StopIteration) as error:
        raise OSError(f"Could not restrict {path} to the current user: {error}") from error


def _writeNewFile(path: Path, data: bytes, mode: int) -> None:
    """Create ``path`` with ``mode``, failing if it already exists.

    A mode that shuts out group and others is enforced before any data is
    written, so the contents are never readable by anyone else.
    """
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, "wb") as handle:
        if mode & 0o077 == 0:
            _restrictToCurrentUser(path)
        handle.write(data)


def generateKeyPair(privatePath: Path, keyType: KeyType, comment: str, passphrase: str | None) -> Path:
    """Write a new key pair to ``privatePath`` and ``privatePath.pub``; returns the public path.

    Raises FileExistsError if either file is already there, ValueError for a
    bad comment, and OSError if the files cannot be written.
    """
    if "\n" in comment or "\r" in comment:
        raise ValueError("The comment must be a single line")
    publicPath = privatePath.with_name(privatePath.name + ".pub")
    for path in (privatePath, publicPath):
        if path.exists():
            raise FileExistsError(f"{path} already exists")

    privateKey = _newPrivateKey(keyType)
    encryption: serialization.KeySerializationEncryption
    if passphrase:
        encryption = serialization.BestAvailableEncryption(passphrase.encode("utf-8"))
    else:
        encryption = serialization.NoEncryption()
    privateBytes = privateKey.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, encryption
    )
    publicLine = privateKey.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    ).decode("ascii")
    if comment.strip():
        publicLine = f"{publicLine} {comment.strip()}"

    privatePath.parent.mkdir(parents=True, exist_ok=True, mode=KEY_DIR_MODE)
    _writeNewFile(privatePath, privateBytes, PRIVATE_KEY_MODE)
    _writeNewFile(publicPath, (publicLine + "\n").encode("ascii"), PUBLIC_KEY_MODE)
    return publicPath


def readPublicKey(path: Path) -> str:
    """Return the single public key line in ``path``; raises ValueError otherwise."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"{path} could not be read: {error}") from error
    if "PRIVATE KEY" in text:
        raise ValueError(f"{path} is a private key; choose the matching .pub file")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"{path} is empty")
    if len(lines) > 1:
        raise ValueError(f"{path} holds more than one line; a public key file has exactly one")
    parts = lines[0].split()
    if len(parts) < 2 or not _KEY_TYPE_PATTERN.match(parts[0]) or not _BASE64_PATTERN.match(parts[1]):
        raise ValueError(f"{path} does not look like an OpenSSH public key")
    return lines[0]


def _shellQuote(text: str) -> str:
    """Single-quote ``text`` for a POSIX shell."""
    return "'" + text.replace("'", "'\\''") + "'"


def _splitMarker(marker: str) -> str:
    """Write a marker as two shell-concatenated halves.

    The shell prints the whole marker, but the command text never contains
    it, so a server that echoes the command back cannot look like a success.
    """
    half = len(marker) // 2
    return f"{marker[:half]}''{marker[half:]}"


def buildInstallKeyCommand(publicKey: str) -> str:
    """Return a shell command that appends ``publicKey`` once and fixes permissions.

    The lookup matches the key type and material only, so the same key with
    another comment is recognised as already present. A file whose last key
    has no newline after it gets one first, so the new key never runs into
    the old one's line. Errors are folded into stdout so the caller sees them.
    """
    keyIdentity = " ".join(publicKey.split()[:2])
    authorized = "~/.ssh/authorized_keys"
    # tail -c 1 prints the last byte; a newline disappears in the substitution, anything else does not.
    endWithNewline = f'if [ -s {authorized} ] && [ -n "$(tail -c 1 {authorized})" ]; then echo >> {authorized}; fi'
    return (
        f"{{ umask 077; mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch {authorized} && "
        f"if grep -qF {_shellQuote(keyIdentity)} {authorized}; then echo {_splitMarker(PRESENT_MARKER)}; "
        f"else {endWithNewline} && printf '%s\\n' {_shellQuote(publicKey)} >> {authorized} && "
        f"echo {_splitMarker(INSTALLED_MARKER)}; fi && chmod 600 {authorized}; }} 2>&1"
    )


def parseInstallOutput(output: str) -> bool:
    """Return True if the key was added, False if it was already there."""
    if INSTALLED_MARKER in output:
        return True
    if PRESENT_MARKER in output:
        return False
    if not output.strip():
        raise KeyInstallError("The server returned no output")
    raise KeyInstallError(f"Unexpected reply from the server: {output.strip()}")


def installPublicKey(client: SshClient, publicKey: str) -> bool:
    """Install ``publicKey`` for the connected user. Returns True if it was newly added."""
    return parseInstallOutput(client.runCommand(buildInstallKeyCommand(publicKey)))
