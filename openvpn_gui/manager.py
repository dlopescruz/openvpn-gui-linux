"""Runs OpenVPN (through pkexec) and talks to it over the Management Interface."""
from __future__ import annotations

import os
import secrets
import shutil
import socket
import tempfile
import time

from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from PySide6.QtNetwork import QHostAddress, QTcpSocket

from . import i18n, protocol
from .profiles import Profile

_OPENVPN_PATHS = ("/usr/sbin/openvpn", "/usr/local/sbin/openvpn", "/sbin/openvpn")


def _find_openvpn() -> str | None:
    # On Debian, /usr/sbin is usually not in a regular user's PATH.
    return shutil.which("openvpn") or next(
        (p for p in _OPENVPN_PATHS if os.access(p, os.X_OK)), None
    )


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class VpnSession(QObject):
    """One VPN connection. Emitted states: STARTING, CONNECTING, WAIT, AUTH, GET_CONFIG,
    ASSIGN_IP, ADD_ROUTES, CONNECTED, RECONNECTING, EXITING (from OpenVPN) and
    AUTH_FAILED, DISCONNECTED, FAILED (ours)."""

    state_changed = Signal(str, str)        # (state, detail)
    log = Signal(str)
    traffic = Signal(int, int)              # (bytes received, bytes sent)
    auth_requested = Signal(str, bool, bool)  # (MFA prompt, echo, is_retry)

    def __init__(self, profile: Profile, parent: QObject | None = None):
        super().__init__(parent)
        self._profile = profile
        self._proc: QProcess | None = None
        self._sock: QTcpSocket | None = None
        self._buf = ""
        self._port = 0
        self._mgmt_pw = secrets.token_urlsafe(24)
        self._pwfile: str | None = None
        self._mgmt_ok = False
        self._mgmt_authed = False
        self._mgmt_loss_logged = False
        self._auth_failed = False
        self._stopping = False
        self.username = ""
        self.password = ""

    # ---------- lifecycle ----------
    def start(self, username: str, password: str) -> None:
        self.username, self.password = username, password
        openvpn, pkexec = _find_openvpn(), shutil.which("pkexec")
        if not openvpn or not pkexec:
            missing = "openvpn" if not openvpn else "pkexec (polkit)"
            self.state_changed.emit("FAILED", i18n.tr("manager.not_found", missing=missing))
            return

        self._port = _free_port()
        fd, self._pwfile = tempfile.mkstemp(prefix="ovpn-mgmt-", dir=os.environ.get("XDG_RUNTIME_DIR"))
        with os.fdopen(fd, "w") as f:  # mkstemp already creates the file with mode 0600
            f.write(self._mgmt_pw + "\n")

        args = [
            openvpn, "--config", str(self._profile.path),
            "--management", "127.0.0.1", str(self._port), self._pwfile,
            "--management-query-passwords",  # credentials come from the GUI, not the terminal
            "--management-hold",             # do not connect until 'hold release'
            "--auth-retry", "interact",      # wrong password/MFA -> ask again
        ]
        if self._profile.mfa_text:
            # A static-challenge answer contains a single-use code, so caching it
            # is pointless: let OpenVPN ask the GUI again on renegotiation.
            # Without MFA we keep the credentials cached (as the Windows client
            # does) so a long transfer survives the hourly TLS renegotiation
            # instead of being interrupted by a new password request.
            args.append("--auth-nocache")
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyRead.connect(self._on_output)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_proc_error)
        self._proc = proc
        self.state_changed.emit("STARTING", "")
        proc.start(pkexec, args)
        QTimer.singleShot(300, self._try_connect)

    def stop(self) -> None:
        self._stopping = True
        if self._mgmt_ok and self._sock:
            self._cmd("signal SIGTERM")
        elif self._running():
            self._proc.terminate()
        QTimer.singleShot(8000, self._force_kill)

    def _force_kill(self) -> None:
        if self._running():
            self._proc.kill()

    def management_connected(self) -> bool:
        """True while the management TCP channel is open (used by the watchdog)."""
        return self._mgmt_ok and self._sock is not None

    def _running(self) -> bool:
        return self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

    # ---------- process ----------
    def _on_output(self) -> None:
        text = bytes(self._proc.readAll()).decode("utf-8", "replace")
        for line in text.splitlines():
            if line.strip():
                self.log.emit(line)

    def _on_proc_error(self, err) -> None:
        if err == QProcess.ProcessError.FailedToStart:
            self.state_changed.emit("FAILED", i18n.tr("manager.pkexec_start"))

    def _on_finished(self, code: int, _status) -> None:
        proc, self._proc = self._proc, None
        if proc:
            proc.deleteLater()
        if self._sock:
            self._sock.deleteLater()
            self._sock = None
        self._mgmt_ok = False
        self._mgmt_authed = False
        if self._pwfile:
            try:
                os.unlink(self._pwfile)
            except OSError:
                pass
            self._pwfile = None

        if self._stopping or code == 0:
            self.state_changed.emit("DISCONNECTED", "")
        elif code == 126:
            self.state_changed.emit("FAILED", i18n.tr("manager.auth_cancelled"))
        elif code == 127:
            self.state_changed.emit("FAILED", i18n.tr("manager.polkit_denied"))
        else:
            self.state_changed.emit("FAILED", i18n.tr("manager.exit_error", code=code))

    # ---------- Management Interface ----------
    def _try_connect(self) -> None:
        if not self._running() or self._sock is not None or self._stopping:
            return
        sock = QTcpSocket(self)
        self._sock = sock
        sock.connected.connect(self._on_connected)
        sock.readyRead.connect(self._on_mgmt_data)
        sock.errorOccurred.connect(self._on_sock_error)
        sock.connectToHost(QHostAddress(QHostAddress.SpecialAddress.LocalHost), self._port)

    def _on_sock_error(self, _err) -> None:
        sock = self.sender()
        if sock is None or sock is not self._sock:  # ignore late errors from a replaced socket
            return
        self._sock = None
        sock.deleteLater()
        if self._stopping or not self._running():
            return
        # A suspend/hibernate can drop the loopback TCP connection. _mgmt_ok must
        # be cleared, otherwise _try_connect() refuses to open a new socket and
        # the GUI keeps displaying the last state forever.
        self._mgmt_ok = False
        self._mgmt_authed = False
        # Qt can emit several errors for the same failed connection. Report the
        # loss once per outage; reset this when the management socket comes back.
        if not self._mgmt_loss_logged:
            self._mgmt_loss_logged = True
            self.log.emit(i18n.tr("manager.mgmt_lost"))
            self.state_changed.emit("RECONNECTING", "")
        QTimer.singleShot(300, self._try_connect)

    def _on_connected(self) -> None:
        self._mgmt_ok = True
        self._mgmt_loss_logged = False
        self._sock.write((self._mgmt_pw + "\n").encode())

    def _cmd(self, text: str) -> None:
        if self._sock:
            self._sock.write((text + "\n").encode())

    def _on_mgmt_data(self) -> None:
        sock = self.sender()
        if sock is None or sock is not self._sock:
            return
        self._buf += bytes(sock.readAll()).decode("utf-8", "replace")
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._handle_line(line.rstrip("\r"))

    def _handle_line(self, line: str) -> None:
        # The "ENTER PASSWORD:" prompt has no trailing newline, so it arrives glued to the reply.
        line = line.removeprefix("ENTER PASSWORD:")
        if line.startswith("SUCCESS: password is correct"):
            self._mgmt_authed = True
            self._resume_management()
        elif line.startswith(">HOLD:"):
            # --management-hold is persistent across OpenVPN restarts (including
            # the ping-restart that follows suspend/hibernate). If we ignore this
            # notification, OpenVPN stays parked in HOLD while the GUI keeps
            # showing the last state (usually "Connected").
            self.log.emit(line[6:])
            self.state_changed.emit("RECONNECTING", "")
            if self._mgmt_authed:
                self._resume_management()
        elif line.startswith(">STATE:"):
            self.state_changed.emit(*protocol.parse_state(line[7:]))
        elif line.startswith(">BYTECOUNT:"):
            self.traffic.emit(*protocol.parse_bytecount(line[11:]))
        elif line.startswith(">PASSWORD:"):
            self._handle_password(line[10:])
        elif line.startswith(">FATAL:"):
            self.log.emit(line[7:])

    def _resume_management(self) -> None:
        """Re-enable notifications and release a (possibly repeated) management hold."""
        self._cmd("state on")
        self._cmd("bytecount 2")
        self._cmd("hold release")

    def _handle_password(self, msg: str) -> None:
        kind = protocol.password_kind(msg)
        if kind == "failed":
            self._auth_failed = True
            self.log.emit(i18n.tr("manager.auth_rejected"))
            self.state_changed.emit("AUTH_FAILED", "")
        elif kind == "unsupported":
            self.log.emit(i18n.tr("manager.unsupported", message=msg))
            self.stop()  # e.g. a password-protected private key
        elif kind == "auth":
            challenge, echo = protocol.parse_need_auth(msg)
            retry, self._auth_failed = self._auth_failed, False
            if challenge or retry:
                self.auth_requested.emit(challenge or "", echo, retry)
            else:
                self.submit_auth(self.username, self.password, None)
        # 'token' and 'other': ignore (the auth-token is a secret and must never be logged)

    def submit_auth(self, user: str, password: str, mfa: str | None) -> None:
        self.username, self.password = user, password
        for cmd in protocol.auth_commands(user, password, mfa):
            self._cmd(cmd)
