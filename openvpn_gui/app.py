"""Main window (PySide6)."""
from __future__ import annotations

import time
from pathlib import Path

from keyring.errors import KeyringError
from PySide6.QtCore import Qt, QSettings, QTimer
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from . import i18n, vault
from .graph import TrafficGraph
from .icons import make_icon
from .rates import human_rate
from .manager import VpnSession
from .profiles import Profile, import_profile, load_profiles, remove_profile

STYLE = """
#page { background: #f4f5f7; color: #1f2a44; }
#sidebar { background: #1f2a44; }
#brand { color: white; font-size: 17px; font-weight: 600; padding: 4px 6px 10px 6px; }
#sidebar QLabel { color: #dfe4f0; }
#sidebar QListWidget { background: transparent; border: none; color: #dfe4f0; outline: 0; }
#sidebar QListWidget::item { padding: 10px 12px; border-radius: 6px; }
#sidebar QListWidget::item:selected { background: #2f3d63; color: white; }
#sidebar QComboBox { background: #2f3d63; color: white; border: none; border-radius: 6px; padding: 5px; }
#sidebar QComboBox::drop-down { border: none; }
#title { font-size: 22px; font-weight: 600; color: #1f2a44; }
#muted { color: #6b7488; }
#card { background: white; border: 1px solid #e1e4ea; border-radius: 10px; }
#card QLabel, #card QCheckBox { color: #1f2a44; background: transparent; }
QLineEdit, QPlainTextEdit { background: white; color: #1f2a44; border: 1px solid #ccd1dc;
    border-radius: 6px; padding: 6px; }
#primary { background: #ff6c1a; color: white; border: none; border-radius: 8px;
    padding: 12px 22px; font-weight: 600; font-size: 14px; }
#primary:disabled { background: #c9ccd4; }
#primary[connected="true"] { background: #c0392b; }
#secondary { background: #e3e6ed; color: #1f2a44; border: none; border-radius: 8px;
    padding: 12px 22px; font-weight: 600; font-size: 14px; }
#secondary:hover { background: #d6dae4; }
QDialog#page QLabel { color: #1f2a44; background: transparent; }
QLineEdit#mfa { font-size: 24px; font-family: monospace; padding: 10px; }
#import { background: #2f3d63; color: white; border: none; border-radius: 6px; padding: 9px; }
"""

# Last-resort watchdog. Bytecount arrives every 2 s, but it legitimately pauses
# during HOLD/renegotiation and can be delayed on a busy machine (large scp,
# encryption). This must stay well above those pauses: a false positive tears
# down a healthy tunnel in the middle of a transfer.
STALE_AFTER = 60.0


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


class AuthDialog(QDialog):
    """Asks for the MFA code (and, after a rejection, the username and password again)."""

    def __init__(self, parent, challenge: str, echo: bool, retry: bool, user: str, password: str):
        super().__init__(parent)
        self._challenge, self._echo, self._retry = challenge, echo, retry
        self.setObjectName("page")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 20)
        lay.setSpacing(12)

        self._title = QLabel()
        self._title.setStyleSheet("font-size: 17px; font-weight: 600;")
        lay.addWidget(self._title)

        self._warn = QLabel()
        self._warn.setWordWrap(True)
        self._warn.setStyleSheet("color: #c0392b;")
        if retry:
            lay.addWidget(self._warn)

        self.ed_user, self.ed_pass, self.ed_mfa = QLineEdit(user), QLineEdit(password), None
        self.ed_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self._lbl_user, self._lbl_pass = QLabel(), QLabel()
        if retry:
            form = QFormLayout()
            form.addRow(self._lbl_user, self.ed_user)
            form.addRow(self._lbl_pass, self.ed_pass)
            lay.addLayout(form)

        self._hint = None
        if challenge:
            self._hint = QLabel(challenge)
            self._hint.setWordWrap(True)
            lay.addWidget(self._hint)
            self.ed_mfa = QLineEdit()
            self.ed_mfa.setObjectName("mfa")
            self.ed_mfa.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if not echo:
                self.ed_mfa.setEchoMode(QLineEdit.EchoMode.Password)
            lay.addWidget(self.ed_mfa)
            self.ed_mfa.setFocus()

        lay.addSpacing(6)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self._ok = box.button(QDialogButtonBox.StandardButton.Ok)
        self._cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        self._ok.setIcon(QIcon())
        self._cancel.setIcon(QIcon())
        self._ok.setObjectName("primary")
        self._cancel.setObjectName("secondary")
        self._ok.setDefault(True)  # Enter confirms
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.retranslate()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.tr("auth.title"))
        self._title.setText(i18n.tr("auth.mfa_title" if self._challenge else "auth.credentials_title"))
        if self._retry:
            self._warn.setText(i18n.tr("auth.rejected"))
        self._lbl_user.setText(i18n.tr("common.username"))
        self._lbl_pass.setText(i18n.tr("common.password"))
        self._ok.setText(i18n.tr("common.confirm"))
        self._cancel.setText(i18n.tr("common.cancel"))

    def values(self) -> tuple[str, str, str | None]:
        mfa = self.ed_mfa.text().strip() if self.ed_mfa else None
        return self.ed_user.text().strip(), self.ed_pass.text(), mfa


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self._settings = QSettings("openvpn-gui", "openvpn-gui")
        i18n.set_language(self._settings.value("language", "en", str))
        self.setWindowTitle(i18n.tr("app.title"))
        self.resize(900, 700)
        self.setWindowIcon(make_icon("idle"))
        self.setAcceptDrops(True)
        self.setStyleSheet(STYLE)

        self.profiles = load_profiles()
        self.current: Profile | None = None
        self.session: VpnSession | None = None
        self._quit_when_done = False
        self._tip_shown = False
        self._status_code, self._status_detail = "DISCONNECTED", ""
        self._status_text = i18n.tr("state.DISCONNECTED")
        self._traffic_rx = self._traffic_tx = 0
        self._pending_reconnect: tuple[str, str] | None = None
        self._active_profile_id: str | None = None
        self._auth_dialog: AuthDialog | None = None
        self._ever_connected = False
        self._last_bytecount = time.monotonic()
        self.tray: QSystemTrayIcon | None = None

        # ---- sidebar ----
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(250)
        sl = QVBoxLayout(side)
        brand = QLabel(i18n.tr("app.title"))
        brand.setObjectName("brand")
        self.list = QListWidget()
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._list_menu)
        self.list.currentRowChanged.connect(self._on_row)
        self.btn_import = QPushButton(i18n.tr("import.button"))
        self.btn_import.setObjectName("import")
        self.btn_import.clicked.connect(self._import_dialog)
        lang_row = QWidget()
        lr = QHBoxLayout(lang_row)
        lr.setContentsMargins(0, 0, 0, 0)
        self.lbl_lang = QLabel(i18n.tr("settings.language"))
        self.cmb_lang = QComboBox()
        self.cmb_lang.addItems(i18n.LANGUAGE_NAMES.values())
        self.cmb_lang.setCurrentIndex(i18n.LANGUAGES.index(i18n.language()))
        self.cmb_lang.currentIndexChanged.connect(self._on_language_changed)
        lr.addWidget(self.lbl_lang)
        lr.addWidget(self.cmb_lang, 1)
        sl.addWidget(brand)
        sl.addWidget(self.list, 1)
        sl.addWidget(self.btn_import)
        sl.addWidget(lang_row)

        # ---- empty page ----
        empty = QWidget()
        empty.setObjectName("page")
        el = QVBoxLayout(empty)
        self.empty_msg = QLabel(i18n.tr("empty.message"))
        self.empty_msg.setObjectName("muted")
        self.empty_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_msg)

        # ---- profile page ----
        page = QWidget()
        page.setObjectName("page")
        pl = QVBoxLayout(page)
        pl.setContentsMargins(32, 28, 32, 24)
        self.lbl_name, self.lbl_server = QLabel(), QLabel()
        self.lbl_name.setObjectName("title")
        self.lbl_server.setObjectName("muted")

        self.creds = QFrame()
        self.creds.setObjectName("card")
        form = QFormLayout(self.creds)
        form.setContentsMargins(18, 16, 18, 16)
        self.ed_user, self.ed_pass = QLineEdit(), QLineEdit()
        self.ed_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_pass.returnPressed.connect(self._enter_pressed)
        self.lbl_user, self.lbl_pass = QLabel(i18n.tr("common.username")), QLabel(i18n.tr("common.password"))
        self.chk_save = QCheckBox(i18n.tr("creds.save"))
        self.lbl_mfa = QLabel()
        self.lbl_mfa.setObjectName("muted")
        form.addRow(self.lbl_user, self.ed_user)
        form.addRow(self.lbl_pass, self.ed_pass)
        form.addRow("", self.chk_save)
        form.addRow("", self.lbl_mfa)

        self.btn = QPushButton(i18n.tr("action.connect"))
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(self._toggle)
        self.lbl_status, self.lbl_traffic = QLabel(self._status_text), QLabel()
        self.lbl_status.setStyleSheet("font-weight: 600;")
        self.lbl_traffic.setObjectName("muted")
        self.graph = TrafficGraph()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setStyleSheet("font-family: monospace; font-size: 11px;")

        pl.addWidget(self.lbl_name)
        pl.addWidget(self.lbl_server)
        pl.addSpacing(14)
        pl.addWidget(self.creds)
        pl.addSpacing(10)
        pl.addWidget(self.btn)
        pl.addWidget(self.lbl_status)
        pl.addWidget(self.lbl_traffic)
        pl.addWidget(self.graph)
        pl.addWidget(self.log, 1)

        self.stack = QStackedWidget()
        self.stack.addWidget(empty)
        self.stack.addWidget(page)

        root = QWidget()
        rl = QHBoxLayout(root)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(side)
        rl.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        self._refresh_list()
        self._setup_tray()

        # On Linux time.monotonic() stops during suspend/hibernate while time.time()
        # keeps advancing. A large drift means the machine just woke up.
        self._mono, self._wall = time.monotonic(), time.time()
        self._resume_timer = QTimer(self)
        self._resume_timer.timeout.connect(self._check_resume)
        self._resume_timer.timeout.connect(self._check_stale_tunnel)
        self._resume_timer.start(5_000)

    # ---------- language ----------
    def _on_language_changed(self, index: int) -> None:
        code = i18n.LANGUAGES[index]
        i18n.set_language(code)
        self._settings.setValue("language", code)
        self._retranslate()

    def _retranslate(self) -> None:
        self.setWindowTitle(i18n.tr("app.title"))
        self.btn_import.setText(i18n.tr("import.button"))
        self.lbl_lang.setText(i18n.tr("settings.language"))
        self.empty_msg.setText(i18n.tr("empty.message"))
        self.lbl_user.setText(i18n.tr("common.username"))
        self.lbl_pass.setText(i18n.tr("common.password"))
        self.chk_save.setText(i18n.tr("creds.save"))
        self.btn.setText(i18n.tr("action.disconnect") if self.session else i18n.tr("action.connect"))
        if self.current:
            self.lbl_server.setText(i18n.tr("profile.server", server=self.current.server))
            self.lbl_mfa.setText(i18n.tr("profile.mfa_hint") if self.current.mfa_text else "")
        self._set_status(self._status_code, self._status_detail, refresh_tip=False)
        self._update_traffic_label()
        if self.tray:
            self.act_show.setText(i18n.tr("tray.show_hide"))
            self.act_disconnect.setText(i18n.tr("tray.disconnect"))
            self.act_quit.setText(i18n.tr("tray.quit"))
            self._refresh_tray_tip()
        if self._auth_dialog:
            self._auth_dialog.retranslate()

    # ---------- profiles ----------
    def _refresh_list(self, select_id: str | None = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for p in self.profiles:
            self.list.addItem(QListWidgetItem(p.name))
        self.list.blockSignals(False)
        row = next((i for i, p in enumerate(self.profiles) if p.id == select_id), 0 if self.profiles else -1)
        self.list.setCurrentRow(row)
        self._on_row(row)

    def _on_row(self, row: int) -> None:
        if row < 0 or row >= len(self.profiles):
            self.current = None
            self.stack.setCurrentIndex(0)
            return
        p = self.current = self.profiles[row]
        self.stack.setCurrentIndex(1)
        self.lbl_name.setText(p.name)
        self.lbl_server.setText(i18n.tr("profile.server", server=p.server))
        self.creds.setVisible(p.needs_auth)
        self.lbl_mfa.setText(i18n.tr("profile.mfa_hint") if p.mfa_text else "")
        self.lbl_mfa.setVisible(bool(p.mfa_text))
        saved = vault.load(p.id)
        self.ed_user.setText(saved[0] if saved else "")
        self.ed_pass.setText(saved[1] if saved else "")
        self.chk_save.setChecked(saved is not None)

    def _import_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, i18n.tr("import.title"), str(Path.home()), i18n.tr("import.filter"))
        if path:
            self._import_path(Path(path))

    def _import_path(self, path: Path) -> None:
        try:
            p = import_profile(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, i18n.tr("import.error_title"), str(e))
            return
        # Importing while connected must not switch the active profile used by
        # the running session, nor replace credentials typed for that session.
        connected = self.session is not None
        user, password = self.ed_user.text(), self.ed_pass.text()
        self.profiles.append(p)
        self._refresh_list(self._active_profile_id if connected else p.id)
        if connected:
            self.ed_user.setText(user)
            self.ed_pass.setText(password)
            QMessageBox.information(
                self, i18n.tr("import.connected_title"),
                i18n.tr("import.connected_note", name=p.name))

    def _list_menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        if not item or self.session:
            return
        menu = QMenu(self)
        act = menu.addAction(i18n.tr("remove.menu"))
        if menu.exec(self.list.mapToGlobal(pos)) is act:
            p = self.profiles[self.list.row(item)]
            if QMessageBox.question(
                    self, i18n.tr("remove.title"),
                    i18n.tr("remove.question", name=p.name)) == QMessageBox.StandardButton.Yes:
                remove_profile(p)
                vault.delete(p.id)
                self.profiles = [x for x in self.profiles if x.id != p.id]
                self._refresh_list()

    def dragEnterEvent(self, ev) -> None:
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev) -> None:
        for url in ev.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith((".ovpn", ".conf")):
                self._import_path(Path(path))

    # ---------- connection ----------
    def _enter_pressed(self) -> None:
        if not self.session:
            self._start()

    def _toggle(self) -> None:
        if self.session:
            self.btn.setEnabled(False)
            self.session.stop()
        else:
            self._start()

    def _start(self) -> None:
        p = self.current
        user, pw = self.ed_user.text().strip(), self.ed_pass.text()
        if p.needs_auth and (not user or not pw):
            QMessageBox.information(
                self, i18n.tr("credentials.title"), i18n.tr("credentials.missing"))
            return
        if not self.chk_save.isChecked():
            vault.delete(p.id)
        self.log.clear()
        self._clear_traffic()
        self._ever_connected = False
        self._last_bytecount = time.monotonic()
        self._active_profile_id = p.id
        s = self.session = VpnSession(p, self)
        s.state_changed.connect(self._on_state)
        s.log.connect(self.log.appendPlainText)
        s.traffic.connect(self._on_traffic)
        s.auth_requested.connect(self._on_auth)
        self._set_busy(True)
        s.start(user, pw)

    def _on_auth(self, challenge: str, echo: bool, retry: bool) -> None:
        s = self.session
        dlg = self._auth_dialog = AuthDialog(self, challenge, echo, retry, s.username, s.password)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        self._auth_dialog = None
        if accepted:
            s.submit_auth(*dlg.values())
        else:
            s.stop()

    def _set_status(self, code: str, detail: str = "", refresh_tip: bool = True) -> None:
        self._status_code, self._status_detail = code, detail
        if code == "FAILED":
            text = i18n.tr("status.failed", detail=detail)
            color = "#c0392b"
        elif code == "CONNECTED" and detail:
            text = i18n.tr("status.connected_ip", ip=detail)
            color = "#1e8e3e"
        else:
            key = f"state.{code}"
            text = i18n.tr(key) if i18n.has(key) else code
            color = {"CONNECTED": "#1e8e3e", "AUTH_FAILED": "#c0392b"}.get(code, "#1f2a44")
        self._status_text = text
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet(f"font-weight: 600; color: {color};")
        if refresh_tip:
            self._refresh_tray_tip()

    def _on_state(self, code: str, detail: str) -> None:
        # Any transition (HOLD, renegotiation, reconnect) legitimately pauses
        # bytecount notifications; restart the watchdog clock.
        self._last_bytecount = time.monotonic()
        self._set_status(code, detail)
        if code == "CONNECTED":
            self._ever_connected = True
            self._save_credentials()
        elif code in ("DISCONNECTED", "FAILED"):
            if self.session:
                self.session.deleteLater()
                self.session = None
            self._active_profile_id = None
            self._set_busy(False)
            self._clear_traffic()
            self._finish_pending_reconnect()
            if self._quit_when_done:
                QApplication.quit()
                return
        self._update_tray(code)

    def _save_credentials(self) -> None:
        if self.chk_save.isChecked() and self.session and self.current:
            try:  # only save after a successful authentication
                vault.save(self.current.id, self.session.username, self.session.password)
                self.log.appendPlainText(i18n.tr("auth.saved_log"))
            except KeyringError as e:
                self.log.appendPlainText(i18n.tr("auth.save_error_log", error=e))

    def _set_busy(self, busy: bool) -> None:
        self.btn.setText(i18n.tr("action.disconnect") if busy else i18n.tr("action.connect"))
        self.btn.setProperty("connected", busy)
        self.btn.style().unpolish(self.btn)
        self.btn.style().polish(self.btn)
        self.btn.setEnabled(True)
        # Import stays available while connected: a new .ovpn is saved for later use.
        for w in (self.creds, self.list):
            w.setEnabled(not busy)
        self.btn_import.setEnabled(True)

    # ---------- suspend / hibernate / watchdog ----------
    def _queue_restart(self, reason: str) -> None:
        s = self.session
        if not s or self._pending_reconnect:
            return
        self.log.appendPlainText(i18n.tr("watchdog.restart", reason=reason))
        self._pending_reconnect = (s.username, s.password)
        s.stop()

    def _check_resume(self) -> None:
        """CLOCK_MONOTONIC stops during suspend; CLOCK_REALTIME does not."""
        mono, wall = time.monotonic(), time.time()
        drift = (wall - self._wall) - (mono - self._mono)
        self._mono, self._wall = mono, wall
        if drift <= 5 or not self.session or self._pending_reconnect:
            return
        # Restart immediately: OpenVPN can still emit bytecount updates while the
        # state is WAIT after a resume, which looks like recovery but does not
        # navigate. A fresh process is the reliable behaviour (and asks 2FA again).
        self._queue_restart(i18n.tr("watchdog.resumed", seconds=f"{drift:.0f}"))

    def _check_stale_tunnel(self) -> None:
        """Last-resort watchdog for a connection the GUI still shows as CONNECTED.

        Only act when the management channel is alive, no authentication prompt
        is open and the state is really CONNECTED. During HOLD/renegotiation or
        a management reconnect the byte counters legitimately stop, and killing
        OpenVPN then would interrupt a transfer that is about to recover.
        """
        s = self.session
        if not s or not self._ever_connected or self._pending_reconnect:
            return
        if self._auth_dialog is not None or not s.management_connected():
            return
        if self._status_code != "CONNECTED":
            return
        if time.monotonic() - self._last_bytecount > STALE_AFTER:
            self._queue_restart(i18n.tr("watchdog.stale"))

    def _finish_pending_reconnect(self) -> None:
        creds = self._pending_reconnect
        self._pending_reconnect = None
        if not creds:
            return
        self.ed_user.setText(creds[0])
        self.ed_pass.setText(creds[1])
        self._last_bytecount = time.monotonic()
        QTimer.singleShot(500, self._start)

    # ---------- traffic ----------
    def _update_traffic_label(self) -> None:
        if self._traffic_rx or self._traffic_tx:
            self.lbl_traffic.setText(i18n.tr(
                "traffic.total", down=human(self._traffic_rx), up=human(self._traffic_tx)))
        else:
            self.lbl_traffic.clear()

    def _clear_traffic(self) -> None:
        self._traffic_rx = self._traffic_tx = 0
        self.lbl_traffic.clear()
        self.graph.reset()

    def _on_traffic(self, rx: int, tx: int) -> None:
        self._last_bytecount = time.monotonic()
        self._traffic_rx, self._traffic_tx = rx, tx
        self._update_traffic_label()
        self.graph.add_sample(rx, tx)
        self._refresh_tray_tip()

    # ---------- system tray ----------
    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return  # no tray (e.g. GNOME without the extension): closing the window quits the app
        tray = QSystemTrayIcon(make_icon("idle"), self)
        menu = QMenu(self)
        self.act_show = menu.addAction(i18n.tr("tray.show_hide"))
        self.act_show.triggered.connect(self._toggle_window)
        self.act_disconnect = menu.addAction(i18n.tr("tray.disconnect"))
        self.act_disconnect.setEnabled(False)
        self.act_disconnect.triggered.connect(self._tray_disconnect)
        menu.addSeparator()
        self.act_quit = menu.addAction(i18n.tr("tray.quit"))
        self.act_quit.triggered.connect(self._request_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._tray_activated)
        self._refresh_tray_tip_for(tray)
        tray.show()
        self.tray, self._tray_menu = tray, menu

    def _update_tray(self, code: str) -> None:
        if not self.tray:
            return
        kind = "connected" if code == "CONNECTED" else \
            "idle" if code in ("DISCONNECTED", "FAILED") else "busy"
        icon = make_icon(kind)
        self.tray.setIcon(icon)
        self.setWindowIcon(icon)
        self.act_disconnect.setEnabled(self.session is not None)
        self._refresh_tray_tip()

    def _refresh_tray_tip_for(self, tray: QSystemTrayIcon) -> None:
        tip = i18n.tr("tray.tooltip", status=self._status_text)
        if self.session and self._status_code == "CONNECTED":
            down, up = self.graph.rates()
            tip += f"\n↓ {human_rate(down)}   ↑ {human_rate(up)}"
        tray.setToolTip(tip)

    def _refresh_tray_tip(self) -> None:
        if self.tray:
            self._refresh_tray_tip_for(self.tray)

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:  # single click
            self._toggle_window()

    def _toggle_window(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.bring_to_front()

    def bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_disconnect(self) -> None:
        if self.session:
            self.btn.setEnabled(False)
            self.session.stop()

    def _request_quit(self) -> None:
        if self.session:
            self.bring_to_front()
            ask = QMessageBox.question(
                self, i18n.tr("quit.title"), i18n.tr("quit.question"))
            if ask == QMessageBox.StandardButton.Yes:
                self._quit_when_done = True
                self.session.stop()
        else:
            QApplication.quit()

    def closeEvent(self, ev) -> None:
        inst = QGuiApplication.instance()  # isSavingSession() is an instance method, not a static one
        if inst is not None and inst.isSavingSession():  # the session is ending (logout/shutdown): do not get in the way
            ev.accept()
            return
        ev.ignore()
        if self.tray:
            self.hide()  # the connection keeps running; the tray icon stays active
            print("[gui] " + i18n.tr("tray.close_hint"), flush=True)
            if not self._tip_shown:
                self._tip_shown = True
                self.tray.showMessage(
                    i18n.tr("tray.running_title"), i18n.tr("tray.running_message"),
                    QSystemTrayIcon.MessageIcon.Information, 6000)
        else:
            self._request_quit()
