"""应用入口。"""

from __future__ import annotations

import sys

from PySide6.QtGui import QFont
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from mailclient.core.account_manager import AccountManager, AppConfig, app_dir
from mailclient.core.logging import setup_logging
from mailclient.ui.theme import APP_QSS, UI_FONT


def _acquire_single_instance() -> QLocalServer | None:
    socket = QLocalSocket()
    socket.connectToServer("LocalMail.inst")
    if socket.waitForConnected(300):
        socket.write(b"raise")
        socket.flush()
        socket.waitForBytesWritten(300)
        socket.disconnectFromServer()
        return None

    QLocalServer.removeServer("LocalMail.inst")
    server = QLocalServer()
    server.listen("LocalMail.inst")
    return server


def main() -> int:
    setup_logging(app_dir() / "logs")

    app = QApplication(sys.argv)
    app.setApplicationName("LocalMail")
    app.setApplicationDisplayName("LocalMail")
    app.setOrganizationName("LocalMail")
    app.setStyle("Fusion")

    font = QFont(UI_FONT)
    font.setPointSize(9)
    app.setFont(font)
    app.setStyleSheet(APP_QSS)

    lock = _acquire_single_instance()
    if lock is None:
        QMessageBox.information(None, "LocalMail", "LocalMail 已在运行，请切换到已打开的窗口。")
        return 0

    config = AppConfig()
    manager = AccountManager(config)

    from mailclient.ui.main_window import MainWindow

    window = MainWindow(manager)
    window.show()

    def _on_new_connection():
        conn = lock.nextPendingConnection()
        if conn:
            conn.readyRead.connect(lambda: (window.raise_(), window.activateWindow()))
            conn.disconnected.connect(conn.deleteLater)

    lock.newConnection.connect(_on_new_connection)

    manager.start()
    exit_code = app.exec()
    manager.stop_all()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
