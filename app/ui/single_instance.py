"""Cross-platform single-instance IPC guard using Qt QLocalServer/QLocalSocket."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QAbstractSocket, QLocalServer, QLocalSocket


def build_ipc_server_name(data_dir: Path) -> str:
    """Return a deterministic, per-data-dir IPC server name."""
    digest = hashlib.sha256(str(data_dir.resolve()).encode("utf-8")).hexdigest()[:12]
    return f"VerificadorNotasUNETI_{digest}"


class SingleInstanceGuard(QObject):
    """Prevents duplicate desktop instances and forwards activation requests."""

    activate_requested = Signal()

    def __init__(self, data_dir: Path, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.server_name = build_ipc_server_name(data_dir)
        self._server: Optional[QLocalServer] = None

    def try_notify_running(self, timeout_ms: int = 750) -> bool:
        """Probe an existing instance; if found, ask it to focus & show a toast."""
        socket = QLocalSocket(self)
        socket.connectToServer(self.server_name)
        if not socket.waitForConnected(timeout_ms):
            socket.abort()
            return False

        socket.write(b"ACTIVATE\n")
        socket.flush()
        socket.waitForBytesWritten(500)
        socket.waitForReadyRead(300)
        socket.disconnectFromServer()
        return True

    def start_server(self) -> bool:
        """Bind the local IPC server, recovering cleanly from stale sockets."""
        server = QLocalServer(self)
        server.newConnection.connect(self._on_new_connection)
        if not server.listen(self.server_name):
            if server.serverError() == QAbstractSocket.SocketError.AddressInUseError:
                QLocalServer.removeServer(self.server_name)
                if not server.listen(self.server_name):
                    return False
            else:
                return False
        self._server = server
        return True

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            client = self._server.nextPendingConnection()
            if client is None:
                continue
            client.waitForReadyRead(250)
            payload = bytes(client.readAll()).decode("utf-8", errors="ignore").strip()
            client.write(b"OK\n")
            client.flush()
            client.waitForBytesWritten(250)
            client.disconnectFromServer()
            client.deleteLater()
            if not payload or payload.startswith("ACTIVATE"):
                self.activate_requested.emit()

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None
