<p align="center"><img src="src/ohmyssh/ui/icons/app.svg" width="128" alt="ohmyssh logo: two interlocked gold rings on a blue and teal tile"></p>

# ohmyssh

A Python desktop port of [OmnySSH](https://github.com/timhartmann7/omnyssh): an SSH client with a live server dashboard, built with PySide6 (Qt), paramiko, and pyte. It runs from source on Windows, macOS, and Linux, and can be packaged as a standalone Windows executable, macOS app bundle, or Linux program with PyInstaller.

## What it does today (Phases 1 and 2)

- **Hosts from your SSH config.** `~/.ssh/config` is read at startup, including `Include` files and `ProxyJump`.
- **Saving to your SSH config.** New hosts go into `~/.ssh/config` by default, so plain `ssh` sees them too; the Add host dialog's "Save in" choice can keep a host in the app instead. Editing a host from the config rewrites only the lines the app manages inside its own `Host` block: `HostName`, `User`, `Port`, `IdentityFile`, `ProxyJump`, the forwards, and a `# tags:` comment that carries the app's tags. Comments, blank lines, indentation, other directives, `Match` and wildcard blocks, and `Include` lines are left byte for byte as they were, and a host defined in an included file is edited in that file. A `Host` line with several names, such as `Host Hermes (jebba)`, is one block, so the dialog warns that the edit applies to the other names too. Every write first copies the file to `working/backups/` (the last ten are kept), goes through a temporary file, and is read back before it is accepted.
- **App-managed hosts.** Hosts kept in the app live in `hosts.toml` and are edited there.
- **Defaults the hosts can override.** `Ctrl+,` or the Settings button edits the keepalive interval, keepalive count, identity file, and compression that every host inherits. They are saved as the `Host *` block at the end of `~/.ssh/config`; `ssh` takes the first value it finds for a setting, so a `Host *` block that sits above the hosts would override them, and an existing one higher up is moved to the end when you save. Each host dialog has its own keepalive and compression rows that default to "Use global". The app's connections use the same host-first precedence: the interval becomes the paramiko keepalive, compression is negotiated, and the global identity file is tried when a host has none. `ServerAliveCountMax` is written for `ssh` only, since paramiko has no equivalent.
- **Removing hosts.** The red trash button beside a host's name, the Edit host dialog, and the card's right-click menu all offer it, each asking first. A host kept in the app is deleted from `hosts.toml`. A host from `~/.ssh/config` is hidden from the dashboard rather than deleted from the file; its name goes into `hidden_hosts` in `hosts.toml`, and removing it from that list brings the host back.
- **Live dashboard.** Every host is a card with CPU, RAM, and disk bars, OS name, uptime, load average, a Docker badge with the running container count, and the top three processes. Bars turn yellow at 60% and red at 85%. Cards refresh on a timer and can be grouped by tag.
- **Real terminals.** Click the terminal button beside a host's name, or double-click the card, to open a tabbed terminal with a full PTY, colors, scrollback (mouse wheel), and paste with `Ctrl+Shift+V` or `Shift+Insert`.
- **Select and copy.** Drag to select, double-click a word, triple-click a line. To select more than one screen, keep dragging past the top or bottom edge and the terminal scrolls on its own, faster the farther the pointer is from the edge. `Ctrl+Shift+C` or `Ctrl+Insert` copies, and the right-click menu has Copy and Paste. A selection stays on its lines while you scroll back and while new output arrives, because it is anchored to the scrollback buffer, not the screen. Output that arrives while you are dragging leaves the view where it is, and the view returns to the bottom with the next output after you let go. `Ctrl+C` is still the interrupt.
- **Search.** `Ctrl+K` filters hosts and open terminal tabs by name, hostname, or tag. Enter opens or switches.
- **Port forwarding.** Each host can carry local (`ssh -L`), remote (`ssh -R`), and dynamic SOCKS (`ssh -D`) forwards, in OpenSSH's `[bind_address:]port:host:hostport` notation. `LocalForward`, `RemoteForward`, and `DynamicForward` lines in `~/.ssh/config` are picked up, and app-managed hosts edit theirs in the host dialog. The card lists a host's forwards with a Start/Stop tunnel button and a status line. One tunnel per host carries every forward; it binds its local ports up front, reconnects with a backoff when the connection drops, and keeps the ports while it does. SOCKS4, SOCKS4a, and SOCKS5 without authentication are accepted on dynamic forwards.
- **SFTP file browser.** The folder button beside a host's name opens a tab with your local disk on the left and the host on the right. Each pane shows name, size, and modified time, with a `..` row, an Up button, a path bar you can type into, and a drive switch on Windows. Both sides list in the background so a slow drive or a slow host never freezes the window. Select items on one side and press Upload or Download to copy them, folders included, into the folder shown on the other side. A strip at the bottom shows the current file, bytes, and file count, with Cancel stopping the running transfer and dropping the queued ones. A transfer that would replace existing items asks once per batch. Existing folders are merged into, symlinks and special files are skipped, and a file that fails is skipped while the rest continues; a file that could not even be started leaves whatever was already at its destination alone. File names come from the host, so a name that would put a download anywhere but directly inside the folder you chose, such as `../x`, is refused and named above the panes. Uploads from macOS and Linux carry each file's permission bits; uploads from Windows leave permissions to the host, because Windows reports every file as open to everyone. Browsing keeps working during a transfer because the tab uses two SFTP channels on the one connection. Under each pane, New folder, Rename, Delete, and Refresh act on that side: the remote buttons on the host, the local buttons on your disk. Delete asks once per batch and removes files and empty folders only, and Rename refuses a name that is already taken. Rows can also be dragged: dropping local rows on the remote pane uploads them, dropping remote rows on the local pane downloads them, and dropping onto a folder row puts them inside that folder. Files dragged in from Explorer or Finder, the desktop included, upload to the remote folder on show when dropped anywhere on the SFTP tab, or into a folder row when dropped on one; drive roots, missing paths, and two items with the same name are refused and named above the panes. A drop is always taken as a copy, so the original on your disk is never moved. On Windows, drops from Explorer cannot reach an app that is running as administrator; run ohmyssh as a normal user.
- **Open text files in your editor.** Double-click a file in either pane of the file browser to open it in a text editor that is already installed: Notepad on Windows, the default text editor on macOS, and on Linux the first one installed of GNOME Text Editor, gedit, Kate, KWrite, Mousepad, xed, Pluma, FeatherPad, and Leafpad, or the program named by `text_editor` in `config.toml`. A local file opens where it is. A remote file is downloaded to a working copy under `working/edits`, and each time you save in the editor the copy is written back to the host within a couple of seconds, with "Saved ... to ..." shown above the panes. The remote file keeps its permissions. If the file changed on the host after you opened it, the app asks before replacing it. A file that does not look like text is not opened, a remote file over 10 MB is refused, and working copies are removed when the tab closes, so wait for the "Saved" message before closing. The save writes the file in place, so one that is cut off partway leaves the remote file short until you save again.
- **Generate a key pair.** `Ctrl+G` or the Generate key button asks for the key type (Ed25519 by default, or RSA 4096), a comment, where to save the private key (defaulting to `~/.ssh/id_ed25519`), and an optional passphrase. The files are written in OpenSSH format, the private key with mode 600 and the public key beside it as `.pub`. On Windows, where file modes do nothing, the private key's permissions are cut down to your account alone, which OpenSSH requires before it will use the key. Existing files are never overwritten. When a host asks for a secret, the one you type is tried both as the login password and as the key's passphrase, so a passphrase-protected key works with the same single prompt.
- **Install a public key.** The key button beside a host's name picks a `.pub` file from `~/.ssh` and appends it to the host's `~/.ssh/authorized_keys` over the existing connection, the way `ssh-copy-id` does. The key is added only if it is not already there, the directory is set to 700 and the file to 600, and nothing else on the server is touched. The outcome shows in the status bar. The private key never leaves your machine.
- **One connection per host.** The dashboard poll, every terminal tab, the tunnel, and key installs share a single SSH connection to each host.
- **ProxyJump.** Multi-hop chains such as `ProxyJump bastion,inner` are honored, including nested jumps.
- **Passwords stay in memory.** When key authentication fails you are asked once per host; the secret is kept only until the app exits. A passphrase that unlocks an identity file is also remembered for that file, so other hosts using the same key do not ask again. Nothing is ever written to disk. For a passphrase that survives restarts, load the key into your SSH agent (`ssh-add ~/.ssh/id_ed25519` with the OpenSSH agent running, or Pageant); the app uses agent keys automatically.

### Not yet ported

Snippets, streamer mode, and themes (Phase 3). In SFTP, a file's text preview and dragging rows out to Explorer are not implemented. Upstream's key setup also turns off password login on the server after verifying the key; that part is not ported, and the app never edits `sshd_config`. Tunnels do not start on their own when the app opens; each is started from its card. Metrics are gathered with Linux commands first and fall back to macOS forms for CPU, processes, and OS; `free` is Linux-only so RAM shows "n/a" on macOS hosts. Unknown host keys are accepted and logged; a changed host key is rejected.

## Setup

1. Install [uv](https://docs.astral.sh/uv/): see https://docs.astral.sh/uv/getting-started/installation/
2. Clone this repository and install dependencies:

```powershell
uv sync
```

Python 3.13 is used automatically (see `.python-version`).

## Running

```powershell
uv run ohmyssh
```

or

```powershell
uv run python -m ohmyssh
```

**First launch.** The app makes sure `~/.ssh` exists, and if it holds no private key it offers to generate one, opening the same Generate key dialog with `~/.ssh/id_ed25519` as the default. Whatever you answer, it asks only once; a `first_run_done` marker in the config directory records that, and deleting it brings the offer back. The key button on a host's card installs the new key on that host.

On Windows the app registers its own taskbar identity at startup, so the taskbar shows the ohmyssh logo rather than Python's icon even when run from source.

### Keyboard shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+N` | Add host |
| `F5` | Refresh every host now, including hosts whose password prompt was cancelled |
| `Ctrl+K` | Search hosts and open sessions |
| `Ctrl+G` | Generate an SSH key pair |
| `Ctrl+,` | SSH defaults (the `Host *` block) |
| `Ctrl+Shift+V`, `Shift+Insert` | Paste into the terminal |
| `Ctrl+Shift+C`, `Ctrl+Insert` | Copy the terminal selection |
| Drag, double-click, triple-click | Select text, a word, or a line in the terminal |
| Drag past the top or bottom edge | Scroll the terminal while selecting |
| Mouse wheel | Scroll the terminal back through history |
| Double-click a file in the file browser | Open it in the text editor |

## Configuration

Files live in the per-user config directory: `%APPDATA%\ohmyssh\` on Windows, `~/.config/ohmyssh/` elsewhere. The app was called pyommyssh until October 2026; a folder left under that name is moved to the new one on the next start, as long as the new folder does not exist yet.

### `config.toml`

Every key is optional. These are the defaults:

```toml
[general]
refresh_interval = 30      # seconds between dashboard refreshes, at least 1
text_editor = ""           # program that opens text files from the file browser; empty uses the system's

[ui]
theme = "dark"             # only "dark" exists yet
terminal_font_size = 11    # points, at least 6
```

`text_editor` is a program name or full path, for example `'C:\Program Files\Notepad++\notepad++.exe'` (single quotes keep the backslashes as they are). The program is started with the file as its only argument. On macOS it can also be an app bundle such as `"/Applications/Sublime Text.app"`. A `.bat` or `.cmd` file is refused, because `cmd.exe` would read characters in a file's name as commands; for VS Code, name `Code.exe` and not the `code` command. A file is never opened with whatever its extension is associated with, since for a script fetched from a server that would run it. That is why Linux does not use `xdg-open`: it picks a program by the file's type, and on some desktops that runs a `.desktop` file. If none of the Linux editors listed above is installed, double-clicking shows "No text editor was found" until `text_editor` names one.

The terminal and the host card details use the first of these fonts that is installed: Menlo or Monaco on macOS, Consolas or Cascadia Mono on Windows, DejaVu Sans Mono or Liberation Mono on Linux, and otherwise the system's fixed-pitch font.

### `~/.ssh/config`

The app writes hosts here in plain OpenSSH form, one `Host` block each, appended at the end of the file. A name saved here must be one word with no spaces, `*`, `?`, `!` or `#`, because `ssh` reads `Host web (prod)` as two separate patterns; the host dialog pops up a warning that suggests a hyphenated one like `web-prod` and stays open. A host kept in the app can be called anything. Tags are kept as a comment inside the block, which `ssh` ignores:

```
Host web
    HostName 10.0.0.5
    User deploy
    Port 2222
    IdentityFile ~/.ssh/web_key
    ProxyJump bastion
    LocalForward 8080 localhost:80
    # tags: prod web
```

The defaults live in a `Host *` block kept at the end of the file:

```
Host *
    ServerAliveInterval 60
    ServerAliveCountMax 3
    IdentityFile ~/.ssh/id_rsa
    Compression yes
```

Backups of the file from before each save are in `working/backups/`.

### `hosts.toml`

Written by the app when you choose "App only" for a host. You can also edit it by hand:

```toml
[[hosts]]
name = "web"
hostname = "10.0.0.5"
user = "deploy"
port = 2222
identity_file = "C:/Users/you/.ssh/web_key"
proxy_jump = "bastion"
tags = ["prod", "web"]
local_forwards = ["8080:localhost:80", "127.0.0.1:5432:db.internal:5432"]
remote_forwards = ["9000:127.0.0.1:3000"]
dynamic_forwards = ["1080"]
server_alive_interval = 30     # omit any of these three to inherit the Host * default
server_alive_count_max = 5
compression = false
```

A host here with the same name as one in `~/.ssh/config` takes precedence. A top-level `hidden_hosts = ["name", ...]` list keeps those SSH config hosts off the dashboard.

The three forward lists are optional. A local forward listens on this machine and the server connects onward to `host:hostport`. A remote forward makes the server listen and this machine connects onward. A dynamic forward listens on this machine as a SOCKS proxy and takes only `[bind_address:]port`. Without a bind address a forward listens on loopback only; `*` means every interface. IPv6 addresses go in brackets, as in `[::1]:8080:localhost:80`.

### Logs

Logs go to `working/logs/ohmyssh.log` under the project root when running from source, or beside the executable when packaged. The packaged macOS app cannot write inside its own bundle, so it uses `~/Library/Application Support/ohmyssh/working/logs/ohmyssh.log` instead.

## Building a standalone Windows executable

```powershell
uv run python scripts/build_windows.py
```

That produces `dist/ohmyssh/ohmyssh.exe` with its support files beside it, using `src/ohmyssh/ui/icons/app.ico` as the executable's icon. Add `--onefile` for a single `dist/ohmyssh.exe`, and `--clean` to discard PyInstaller's cache. The full build log is in `working/build/pyinstaller.log`.

One-directory builds start faster and are less likely to be quarantined by antivirus software than one-file builds, which unpack to a temp directory on every launch.

### If Windows Security blocks the app

The Windows build is not code-signed, and Windows Security (Microsoft Defender) sometimes quarantines `ohmyssh.exe` as a threat. It has done this to a v1.1 build, under the name `Behavior:Win32/DefenseEvasion.A!ml`.

The `!ml` at the end of that name means a machine-learning model made the call. The file did not match a known virus. Microsoft does not publish what sets the model off, so the exact cause is unknown, but three things about the build make it a likely target:

- It is unsigned, so Windows has no publisher to check it against.
- Each release is a new file that almost nobody has run yet, so it has no reputation.
- It is packaged with PyInstaller, which wraps Python and the app's code in a small launcher. Plenty of real malware is packaged the same way, and antivirus products often misjudge PyInstaller apps.

For the same reasons, SmartScreen may show "Windows protected your PC" the first time you run a downloaded copy. Click "More info", then "Run anyway".

Every release file is built by GitHub from the source in this repository, by the workflow in `.github/workflows/release.yml`. If you would rather not trust a download, build the app yourself with the command above, or run it from source.

What you can do when the app is blocked:

- **Get the file back.** Open Windows Security, go to "Virus & threat protection", then "Protection history". Open the entry for `ohmyssh.exe` and use Actions to restore or allow it. This changes only your PC.
- **Keep the folder together.** The zip unpacks to an `ohmyssh` folder that holds `ohmyssh.exe` and an `_internal` folder. The program will not start without `_internal` beside it, so move or copy the whole folder, never the exe alone.
- **Tell Microsoft.** Submit the file as a false positive at https://www.microsoft.com/en-us/wdsi/filesubmission. If they agree, they stop flagging that file. A later release is a different file and may need reporting again.
- **Run from source.** `uv run ohmyssh` runs the same code with no packaged executable involved; see [Setup](#setup).

The lasting fix is to sign the executable, which takes a paid code-signing certificate. The release builds are not signed today.

## Building a standalone macOS app

```sh
uv run python scripts/build_macos.py
```

Run that on a Mac; PyInstaller cannot cross-compile, and the bundle is built for the architecture of the Mac doing the build. It produces `dist/ohmyssh.app`, using `src/ohmyssh/ui/icons/app.icns` as the app icon and `com.rev-x.ohmyssh` as the bundle identifier. The same `--onefile` and `--clean` flags apply, and the log is in `working/build/pyinstaller.log` as on Windows.

Add `--dmg` to also produce `dist/ohmyssh.dmg`. The app is staged in `working/build/dmg` beside a link to `/Applications` and compressed with `hdiutil`, so opening the image shows the app and the Applications folder side by side for a drag-to-install. The image does not change how Gatekeeper treats the app: it is still ad-hoc signed, so a copy from another Mac needs right-click, Open the first time.

The bundle is ad-hoc signed, which is enough to run it on the Mac that built it. On another Mac, Gatekeeper quarantines it until the user right-clicks the app and chooses Open the first time.

## Building a standalone Linux program

```sh
uv run python scripts/build_linux.py
```

Run that on Linux; PyInstaller cannot cross-compile, and the program is built for the architecture of the machine doing the build. It produces `dist/ohmyssh/ohmyssh` with its support files beside it. The same `--onefile` and `--clean` flags apply, and the log is in `working/build/pyinstaller.log` as on the other platforms. PyInstaller cannot embed an icon on Linux, so the window icon comes from the bundled SVG at run time.

The program links against the glibc of the machine that built it, so it runs on distributions with a glibc at least that new. Qt also expects the usual X11 or Wayland client libraries, such as `libxcb-cursor0` on Debian and Ubuntu, which desktop installs already have.

## Releasing

Publishing a release on GitHub builds all three apps and attaches them to that release. On the repository's Releases page choose "Draft a new release", pick or create a tag such as `v0.2.0`, and click "Publish release". Or from a terminal:

```sh
gh release create v0.2.0 --generate-notes
```

The workflow in `.github/workflows/release.yml` then runs `scripts/build_windows.py` on a Windows runner, `scripts/build_macos.py --dmg` on an Apple Silicon macOS runner, and `scripts/build_linux.py` on an x64 Ubuntu runner, and uploads the results to the release as assets:

- `ohmyssh-v0.2.0-windows-x64.zip`, the one-directory build; unzip it and run `ohmyssh/ohmyssh.exe`. Windows Security may block it; see [If Windows Security blocks the app](#if-windows-security-blocks-the-app)
- `ohmyssh-v0.2.0-macos-arm64.dmg`, the disk image described above
- `ohmyssh-v0.2.0-linux-x64.tar.gz`, the one-directory build; unpack it and run `ohmyssh/ohmyssh`

The assets appear on the release page a few minutes after publishing, under the release notes, and stay there until the release is deleted. Progress and any build failure show under the Actions tab. Each job also keeps a copy as a workflow artifact on the run, which GitHub discards after its retention period, so the release page is the place to link people to. A draft release does not trigger the build; only publishing does. The macOS build is ad-hoc signed like a local one, so the right-click, Open step still applies.

## Regenerating the icons

After changing the logo in `src/ohmyssh/ui/icons/app.svg`, regenerate both icon files and commit them:

```sh
uv run python scripts/build_icon.py
```

That writes `app.ico` for Windows and `app.icns` for macOS next to the SVG. `--png working/preview.png` also writes a 256 px preview to look at.

## Examples

Runnable scripts that use the core library without the GUI:

```powershell
uv run python examples/list_hosts.py          # print every known host
uv run python examples/probe_host.py myhost   # connect and print dashboard metrics
uv run python examples/forward_port.py myhost -L 8080:localhost:80   # run a tunnel until Ctrl+C
uv run python examples/generate_key.py ~/.ssh/id_ed25519             # write a new key pair
uv run python examples/install_key.py myhost ~/.ssh/id_ed25519.pub   # append a public key to authorized_keys
```

`forward_port.py` uses the host's own forwards when none are given on the command line, and takes any mix of `-L`, `-R`, and `-D` rules otherwise. `generate_key.py` makes an Ed25519 key unless given `--rsa`, and asks for a passphrase when given `--passphrase`. `install_key.py` defaults to `~/.ssh/id_ed25519.pub` when no key file is given.

## Development

```powershell
uv run pytest
```

The suite spins up an in-process SSH server (paramiko) so the SSH client, connection pool, workers, and main window are tested end to end without mocks. Widget tests run headless with the Qt offscreen platform. Warnings fail the suite.

GitHub runs the same suite on Windows, macOS, and Linux for every push and pull request ([tests.yml](.github/workflows/tests.yml)); the results are under the repository's Actions tab.

See [TESTPLAN.md](TESTPLAN.md) for the manual checklist.

## Project layout

```
src/ohmyssh/core/   hosts, sshconfig, forwards, metrics, ssh, connections, tunnel, socks, keys, sftp, textFiles, terminal, config (no Qt)
src/ohmyssh/ui/     terminalWidget, hostCard, dashboard, dialogs, filePane, sftpTab, sftpBridge, remoteEdits, mainWindow, workers
tests/                pytest suite, including the in-process SSH test server
examples/             runnable usage examples
scripts/              build_windows.py, build_macos.py, build_linux.py, build_icon.py
.github/workflows/    tests.yml, runs the suite on Windows, macOS, and Linux for every push and pull request
                      release.yml, builds and attaches the Windows, macOS, and Linux apps when a release is published
working/              logs, build artifacts, working copies of remote files open in an editor (ignored by git)
```

## License

This project follows the upstream OmnySSH license, Apache-2.0.
