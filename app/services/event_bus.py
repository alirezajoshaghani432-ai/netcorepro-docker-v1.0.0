"""
app.services.event_bus
======================
Thread-safe bridge between backend modules and WebSocket clients.

The execution engine, order manager and REST layer all live in different
threads; Flask-SocketIO's ``emit()`` is safe to call from background threads
as long as the SocketIO server is configured with ``async_mode="threading"``.
Every notification is also persisted to the ``notifications`` table so the
dashboard notification center survives restarts.

Usage:
    events = EventBus()
    events.boot(socketio, db)
    events.notify("warning", "اتصال بروکر قطع شد", source="broker")
    events.emit("order_update", {"id": 12, ...})
"""
from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


class EventBus:
    def __init__(self) -> None:
        self._socketio: Any = None
        self._db: Any = None
        self._enabled: bool = False

    # ------------------------------------------------------------------ #
    def boot(self, socketio: Any, db: Any) -> None:
        """Attach the SocketIO server and database handle."""
        self._socketio = socketio
        self._db = db
        self._enabled = socketio is not None

    def shutdown(self) -> None:
        self._socketio = None
        self._enabled = False

    # ------------------------------------------------------------------ #
    # raw realtime events (no persistence)
    # ------------------------------------------------------------------ #
    def emit(self, event: str, data: dict) -> None:
        """Broadcast a realtime event to all connected dashboard clients."""
        if not self._enabled:
            return
        try:
            self._socketio.emit(event, data, namespace="/")
        except Exception:  # never let UI events break trading logic
            logger.debug("emit %s failed", event, exc_info=True)

    # ------------------------------------------------------------------ #
    # notification center (persisted + broadcast)
    # ------------------------------------------------------------------ #
    def notify(self, level: str, title: str, message: str = "",
               source: str = "system") -> Optional[int]:
        """Persist a notification and push it live to the dashboard."""
        nid: Optional[int] = None
        if self._db is not None:
            try:
                nid = self._db.add_notification(level=level, title=title,
                                                message=message, source=source)
            except Exception:
                logger.debug("notification persist failed", exc_info=True)
        self.emit("notification", {
            "id": nid, "level": level, "title": title,
            "message": message, "source": source,
        })
        return nid

    # ------------------------------------------------------------------ #
    # domain helpers used by engine / order manager
    # ------------------------------------------------------------------ #
    def order_update(self, order_dict: dict) -> None:
        self.emit("order_update", order_dict)

    def engine_state(self, status: dict) -> None:
        self.emit("engine_state", status)

    def capital_update(self, snapshot_dict: dict) -> None:
        self.emit("capital_update", snapshot_dict)

    def network_update(self, status_dict: dict) -> None:
        self.emit("network_update", status_dict)
