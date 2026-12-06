# OpenVPN GUI for Linux

A simple graphical client for [OpenVPN](https://openvpn.net/) on Linux, built with Python and Qt (PySide6).
Import your `.ovpn` profile, sign in with username, password and an MFA code, and watch your traffic live —
no terminal needed.

> **Disclaimer:** this is an independent community project. It is not affiliated with, endorsed by, or
> sponsored by OpenVPN Inc. It drives the standard `openvpn` binary installed on your system.

<img width="985" height="733" alt="image" src="https://github.com/user-attachments/assets/6673bf46-9edc-45b6-adb1-9dd10068d547" />
<img width="1136" height="783" alt="image" src="https://github.com/user-attachments/assets/dde38e82-355c-4cb9-9b35-b3fc173063bd" />

## What's new in v2.2.1

- **The bytecount-based watchdog was removed.** It caused false restarts during large transfers: with DCO
  enabled, OpenVPN skips `>BYTECOUNT:` whenever `dco_get_peer_stats()` fails, so a healthy tunnel looked
  "stale" and the GUI killed it. Suspend/hibernate recovery (`>HOLD:` handling plus clock-drift detection) and
  management-link reconnection are unchanged.
- **DCO troubleshooting.** OpenVPN 2.7.9 has DCO bugs (crashes fixed in 2.7.10). If transfers still drop,
  update OpenVPN and/or add `disable-dco` to the profile. See *Troubleshooting*.

## What's new in v2.2

- **Large/long transfers no longer tear down a healthy tunnel**: the stale-tunnel watchdog now waits 60 s
  (instead of 12 s), only acts while the GUI still shows `CONNECTED`, the management channel is alive and no
  authentication prompt is open, and it uses a monotonic clock. A busy machine or a TLS renegotiation can no
  longer be mistaken for a dead tunnel and kill a transfer in progress.
- **Credential caching matches the Windows client**: `--auth-nocache` is now added only for profiles that use a
  `static-challenge` (MFA). For plain username/password profiles OpenVPN keeps the credentials in memory, so
  the hourly TLS renegotiation does not interrupt a long transfer with a new password request. (A server-side
  `auth-token`/`auth-gen-token` remains the way to avoid re-prompts when MFA is used.)

## What's new in v2.1.1

- **Reliable resume again**: after suspend/hibernate the VPN is restarted immediately, so the server asks for the
  2FA code again. The short grace period tried in v2.1 was removed: OpenVPN can keep emitting `>BYTECOUNT:`
  updates while its state is still `WAIT`, which made the GUI report a false recovery (orange tray icon, no
  navigation).
- **No more management-log flood**: "Management connection lost; reconnecting…" is logged once per outage instead
  of once per Qt socket error. Late errors from a socket that was already replaced are ignored.

## What's new in v2

- **Recovers after suspend/hibernate**: the GUI detects the clock jump and restarts the connection instead of
  staying "Connected" with a dead tunnel. It also releases OpenVPN's repeated `management-hold` notifications.
- **Management link recovery**: if the local management socket drops, the GUI reconnects to it and re-enables
  state/bytecount updates.
- **No false restarts on a paused counter**: the GUI no longer tears down a connection just because traffic
  counters paused (important with DCO/offload); suspend/hibernate recovery and management reconnection remain.
- **Interface languages**: English, Português (BR) and Español, selectable in the sidebar and remembered between runs.
- **Import while connected**: new `.ovpn` files can be imported without disconnecting; they are ready for the next connection.

## Features

- **Import profiles** with a button or by dragging an `.ovpn` file onto the window (also while connected)
- **Username and password**, with an optional *Save* checkbox that stores them in the system keyring
  (GNOME Keyring, KWallet or any Secret Service provider) - never in a plain file
- **MFA support**: the one-time code is requested only when the server asks for it and is never stored
  (OpenVPN `static-challenge`)
- **Live status**, byte counters and a real-time download/upload graph (last ~4 minutes)
- **System tray icon** (grey / orange / green by state): closing the window hides it and the connection keeps
  running; the tray menu offers *Show / hide*, *Disconnect* and *Quit*
- **Single instance**: launching the app again brings the running window to the front
- **Runs unprivileged**: only the `openvpn` process is elevated (via polkit's `pkexec`)
- **Three interface languages**: English, Português (BR) and Español, chosen from the sidebar

Tested on **Nobara Linux 44** (Fedora-based) with a profile that uses a client certificate, username/password
and an MFA `static-challenge`. The package names for Debian/Ubuntu and openSUSE below come from the distros'
package catalogs but have not been verified on each system - please open an issue if one is wrong.

## Requirements

- Linux with a graphical desktop (KDE, GNOME, XFCE, ...) and Python 3.9+
- `openvpn` installed
- `pkexec` (polkit) and a user allowed to gain administrator rights (OpenVPN must create a network
  interface, which needs root)
- PySide6 (Qt 6) and the Python `keyring` library
- A running keyring service (GNOME Keyring, KWallet, ...) - only needed for the *Save* option

## Installation

Clone the repository (or unpack a release) into a permanent folder - the desktop launcher stores its path:

```bash
git clone https://github.com/dlopescruz/openvpn-gui-linux.git ~/openvpn-gui
cd ~/openvpn-gui
```

### Debian / Ubuntu

Works with the PySide6 wheels from PyPI inside a virtual environment (Debian 12/13, Ubuntu 22.04+):

```bash
sudo apt update
sudo apt install openvpn pkexec python3 python3-venv python3-pip libxcb-cursor0

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On older releases without a `pkexec` package (for example Ubuntu 22.04), install `policykit-1` instead.

*Alternative without a venv (Debian 13+, Ubuntu 24.10+)*, using the distribution's per-module PySide6 packages:

```bash
sudo apt install openvpn pkexec python3-pyside6.qtcore python3-pyside6.qtgui \
    python3-pyside6.qtwidgets python3-pyside6.qtnetwork python3-keyring
```

### Fedora (and Nobara)

```bash
sudo dnf install openvpn polkit python3-pyside6 python3-keyring xcb-util-cursor
```

`pkexec` is part of the `polkit` package. To use PySide6 from PyPI instead, create a venv as shown above.

### openSUSE

Tumbleweed (system packages):

```bash
sudo zypper install openvpn polkit python3-pyside6 python3-keyring libxcb-cursor0
```

Leap (or if a package above is missing) - use a venv with PySide6 from PyPI:

```bash
sudo zypper install openvpn polkit python3 python3-pip libxcb-cursor0

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On openSUSE the polkit prompt usually asks for the **root** password instead of your own.

### Keyring and system tray

- **GNOME / Ubuntu:** GNOME Keyring is installed by default and unlocked at login.
- **KDE:** KWallet provides the Secret Service.
- **Other desktops:** install `gnome-keyring`, or use KeePassXC with its Secret Service integration enabled.

KDE, XFCE and most desktops show tray icons natively. **GNOME** needs the *AppIndicator and
KStatusNotifierItem Support* extension:

```bash
sudo apt install gnome-shell-extension-appindicator    # Debian/Ubuntu (usually enabled by default on Ubuntu)
sudo dnf install gnome-shell-extension-appindicator    # Fedora
```

Enable it in the *Extensions* app and log out and back in. If no tray is available, closing the window simply
quits the app (after asking for confirmation if a connection is active).

## Running

From the project folder:

```bash
# with a virtual environment
source .venv/bin/activate
python -m openvpn_gui

# with system packages
python3 -m openvpn_gui
```

### Application menu launcher

```bash
bash install-shortcut.sh              # creates the "OpenVPN GUI" launcher and icon
bash install-shortcut.sh --autostart  # same, and also start the app when you log in
bash install-shortcut.sh --remove     # removes the launcher, icon and autostart entry
```

The script uses the project's `.venv` if it exists, otherwise the system `python3`. If you move the folder,
run the script again. The launcher may take a moment (or a re-login) to appear in your menu.

## Usage

1. **Import a profile.** Click *Import profile (.ovpn)* or drag the file onto the window — you can do this even
   while connected. The profile is copied to `~/.local/share/openvpn-gui/profiles/` with owner-only permissions,
   so the original can be deleted. The active connection keeps using its original profile.
2. **Enter your credentials.** Fill in *Username* and *Password*. Tick *Save username and password in the
   system keyring* to keep them; they are only saved after a successful connection.
3. **Connect.** Click *Connect*. The system shows a polkit prompt asking for administrator authorization.
4. **Enter the MFA code** when the *Two-step verification* dialog appears, then press *Confirm* (or Enter).
   The code is never saved.
5. **Monitor the connection.** The status shows *Connected* and your VPN IP, the tray icon turns green, and the
   graph shows download (blue) and upload (orange) speed. The log shows OpenVPN's output.
6. **Run in the background.** Closing the window hides it in the tray; the connection stays up. Click the tray
   icon to show or hide the window. *Quit* in the tray menu exits the app (asking first if connected).
7. **Disconnect** with the *Disconnect* button or from the tray menu.
8. **Remove a profile** (while disconnected): right-click it in the list and choose *Remove profile*. This also
   deletes the saved credentials from the keyring.

### Interface language

Use the **Language** combo at the bottom of the sidebar to switch between **English**, **Português (BR)** and
**Español**. The choice is saved locally via QSettings (usually
`~/.config/openvpn-gui/openvpn-gui.conf`) and applied on the next start. Menus, status messages,
dialogs, tray tooltips and GUI-generated log lines follow the selected language; raw output from OpenVPN and
server-provided MFA prompts are shown as received.

If the server rejects your username, password or code, the authentication dialog reopens with a warning and
editable username/password fields, without restarting the connection.

## How it works

```
GUI (your user)  <--- TCP 127.0.0.1:random port + random password --->  openvpn (root, via pkexec)
```

1. The GUI starts: `pkexec openvpn --config <profile> --management 127.0.0.1 <port> <passwordfile>
   --management-query-passwords --management-hold --auth-retry interact` (plus `--auth-nocache` only when the
   profile uses a `static-challenge`).
2. It connects to OpenVPN's [Management Interface](https://openvpn.net/community-resources/management-interface/)
   on a random local port, protected by a random password stored in a `0600` temporary file.
3. When the server asks for credentials, the GUI answers with `username` / `password` commands
   (using the `SCRV1:` format when a `static-challenge` is present) - nothing sensitive is written to disk or
   put on a command line.
4. State changes and byte counters stream back over the same channel; *Disconnect* sends `signal SIGTERM`.

Project layout:

| Path | Purpose |
| --- | --- |
| `openvpn_gui/app.py` | Main window, authentication dialog, system tray |
| `openvpn_gui/i18n.py` | Translation tables (EN / PT-BR / ES) and `tr()` helper |
| `openvpn_gui/manager.py` | Starts OpenVPN and speaks the Management Interface (Qt) |
| `openvpn_gui/protocol.py` | Pure protocol helpers (no Qt) - unit tested |
| `openvpn_gui/profiles.py` | Parsing, importing and storing `.ovpn` profiles |
| `openvpn_gui/vault.py` | Keyring access for saved credentials |
| `openvpn_gui/rates.py`, `graph.py` | Speed calculation and the traffic graph |
| `openvpn_gui/icons.py` | Tray/window icons generated in code |
| `install-shortcut.sh` | Application-menu launcher installer |
| `tests/test_core.py` | Tests for everything that does not need Qt |

## Security notes

- An imported `.ovpn` usually contains your **private key**. The app keeps it in a folder readable only by your
  user (`~/.local/share/openvpn-gui/`). **Never commit `.ovpn` files to a repository** (they are in `.gitignore`).
- The GUI runs as a regular user; only OpenVPN is elevated, after a polkit authorization.
- Running `openvpn` with an arbitrary profile is equivalent to root access (profiles can run scripts). Only
  import profiles from sources you trust, and **do not add a polkit rule that lets `pkexec` run without a
  password**. A hardened helper that validates the profile (blocking `up`, `down`, `plugin`, `script-security`)
  would be the right way to remove the password prompt.
- Credentials live in the system keyring. The MFA code is never stored.

## Troubleshooting

**Qt "xcb" platform plugin error on start.** Install the Qt cursor library: `libxcb-cursor0` (Debian, Ubuntu,
openSUSE) or `xcb-util-cursor` (Fedora). Run `QT_DEBUG_PLUGINS=1 python -m openvpn_gui` to see exactly which
library is missing.

**`pip` says "externally-managed-environment".** Use a virtual environment (`python3 -m venv .venv`) as shown
in the installation steps instead of installing into the system Python.

**"pkexec (polkit) not found".** Install the polkit package for your distribution (see *Installation*).

**"The system did not authorize running OpenVPN (polkit)".** Your user needs administrator rights (group `sudo`
on Debian/Ubuntu, `wheel` on Fedora), and a polkit authentication agent must be running in your session
(KDE and GNOME provide one).

**"Authorization cancelled".** The polkit prompt was dismissed. Click *Connect* again.

**2FA is requested again after suspend/hibernate.** Expected: the GUI restarts OpenVPN after resume to avoid a
"Connected" state with a dead tunnel, so a fresh authentication is required. TOTP/HOTP codes are single-use and
cannot be replayed. A server-side `auth-token` (`auth-gen-token`) can avoid prompts during *renegotiation in the
same process*, but it is lost when this restart creates a new process.

**A large `scp`/`ssh` transfer drops the VPN after a while.** Look at the OpenVPN banner in the log:
- If it says `[DCO]` / `DCO version:`, the data channel is offloaded to the kernel. OpenVPN 2.7.9 has DCO
  bugs (crashes when querying status during reconnection were fixed in 2.7.10), and the kernel uses a fixed
  replay window that can drop heavily reordered packets under load. Update OpenVPN and, if drops persist, add
  `disable-dco` on its own line in the `.ovpn` (then reconnect) to test.
- If the drop happens around the hour mark, it is TLS renegotiation (`reneg-sec`, usually 3600 s). v2.2 keeps
  credentials cached for username/password profiles; with 2FA, enable `auth-gen-token` on the server.
- If the log shows `ping-restart`, `TLS Error` or packet errors, the network path is the cause: check MTU/MSS
  (`mssfix 1400`, `tun-mtu 1400`), UDP socket buffers (`nstat -az | grep -i Udp`) and prefer `proto udp`
  over `proto tcp`.

**"Could not save to the keyring".** The keyring is not running or is locked. Unlock it (or install one, see
*Keyring and system tray*) and connect again with *Save* ticked.

**No tray icon on GNOME.** Install and enable the AppIndicator extension (see above).

**Connected but names or internal hosts do not resolve.** Check the log. DNS handling depends on your
distribution's OpenVPN: recent versions apply server-pushed DNS settings automatically; older ones may need an
`up` script in the profile.

**Launcher missing from the menu, or it does nothing.** Reopen the menu or log out and back in. If it still does
nothing, run `python -m openvpn_gui` inside the project folder to see the error, and re-run
`bash install-shortcut.sh` if you moved the folder.

**Launched the app again and nothing happened.** That is expected: only one instance runs, and launching again
raises the window that is hidden in the tray.

## Updating and uninstalling

**Update:** `git pull` (and `pip install -r requirements.txt` again if you use a venv). Your profiles and saved
credentials live outside the project folder and are kept. If the folder moved, re-run `bash install-shortcut.sh`.

**Uninstall:**

```bash
cd ~/openvpn-gui && bash install-shortcut.sh --remove   # launcher, icon, autostart entry
rm -rf ~/.local/share/openvpn-gui                       # imported profiles
rm -rf ~/openvpn-gui                                    # the program itself
```

To remove saved passwords too, open your keyring manager (Passwords and Keys / Seahorse on GNOME, KWalletManager
on KDE) and delete the entries for the `openvpn-gui` service.

## Known limitations

- Dynamic challenge/response (`CRV1`) and password-protected private keys are not supported yet
- There is no *Connect* action in the tray menu, and the automatic restart is limited to resume/HOLD/stale-counters
  detection — it is not a general "keep alive" for every kind of network failure
- Not yet packaged (`.deb` / `.rpm` / Flatpak)

## Development

```bash
python3 tests/test_core.py     # or: pytest tests/
```

The tests cover the profile parser, the Management Interface protocol helpers, the speed calculation and the
translation tables.
The Qt parts have no automated tests yet. Contributions and bug reports are welcome - when reporting a
connection problem, please attach the log from the window and **remove any tokens, IP addresses or
certificates you do not want to share**.

## License

Released under the MIT License - see [LICENSE](LICENSE).
