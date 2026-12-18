"""Custom Unslopped Multi-Room Local Gateway Web UI (T10, N06).

Served via Starlette + Uvicorn on http://127.0.0.1:8501.
Works either alongside an external `gateway/main.py` daemon via shared WAL SQLite,
or standalone with an internal background orchestrator thread.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
import urllib.parse
from typing import Any, AsyncIterator, Dict, Optional

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from gateway.config import settings  # noqa: E402
from gateway.main import IoTGatewayOrchestrator, is_orchestrator_locked  # noqa: E402
from gateway.storage.db_manager import DatabaseManager, PRIMARY_ROOM_ID  # noqa: E402

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def _read_external_snapshot(max_age_sec: float = 6.0) -> Optional[Dict[str, Any]]:
    if not os.path.exists(settings.SHARED_STATE_PATH):
        return None
    try:
        if time.time() - os.path.getmtime(settings.SHARED_STATE_PATH) > max_age_sec:
            return None
        with open(settings.SHARED_STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


class LocalWebRuntime:
    """Binds web routes to SQLite and manages optional embedded orchestrator fallback."""

    def __init__(self, db: Optional[DatabaseManager] = None, auto_start_embedded: bool = True) -> None:
        self._custom_db = db is not None
        self.db = db or DatabaseManager()
        self.auto_start_embedded = auto_start_embedded
        self.embedded_orch: Optional[IoTGatewayOrchestrator] = None
        self._orch_thread: Optional[threading.Thread] = None

    def startup(self) -> None:
        if not self.auto_start_embedded:
            return
        # When running against an explicit custom DB (e.g., tests), never attach to host runtime_state
        if not self._custom_db and (_read_external_snapshot() is not None or is_orchestrator_locked()):
            return
        self.embedded_orch = IoTGatewayOrchestrator(db=self.db, lock_host=not self._custom_db)
        self._orch_thread = threading.Thread(target=self.embedded_orch.start, daemon=True)
        self._orch_thread.start()

    def shutdown(self) -> None:
        if self.embedded_orch is not None:
            self.embedded_orch.stop()
            self.embedded_orch = None

    def runner_mode(self) -> str:
        ext = _read_external_snapshot()
        if self.embedded_orch is not None:
            return "standalone_embedded"
        if ext is not None or is_orchestrator_locked():
            return "external_gateway"
        return "db_only"

    def build_state_payload(
        self,
        room_id: Optional[str] = None,
        event_room: Optional[str] = None,
        event_severity: Optional[str] = None,
        event_ack: Optional[bool] = None,
    ) -> Dict[str, Any]:
        rooms = self.db.list_rooms(enabled_only=True)
        ext = _read_external_snapshot()

        live_map: Dict[str, Dict[str, Any]] = {}
        cloud_connected = False
        outbox_count = self.db.count_outbox()

        if self.embedded_orch is not None:
            with self.embedded_orch._lock:
                live_map = {k: dict(v) for k, v in self.embedded_orch._last_room_state.items()}
            cloud_connected = bool(self.embedded_orch.cloud and self.embedded_orch.cloud.connected)
        elif ext is not None:
            live_map = dict(ext.get("rooms") or {})
            cloud_connected = bool(ext.get("cloud_connected", False))
            outbox_count = int(ext.get("outbox_count", outbox_count))

        enriched_rooms = []
        for r in rooms:
            rid = r["room_id"]
            live = live_map.get(rid)
            if live is None:
                hist1 = self.db.get_telemetry_history(room_id=rid, limit=1)
                if hist1:
                    live = hist1[-1]
            r_copy = dict(r)
            r_copy["live"] = live
            enriched_rooms.append(r_copy)

        target_room = room_id if any(r["room_id"] == room_id for r in rooms) else (
            rooms[0]["room_id"] if rooms else PRIMARY_ROOM_ID
        )
        history = self.db.get_telemetry_history(room_id=target_room, limit=90)
        events = self.db.list_events(
            room_id=event_room or None,
            severity=event_severity or None,
            acknowledged=event_ack,
            limit=120,
        )
        event_stats = self.db.get_event_stats(room_id=event_room or None)
        commands = self.db.list_commands(limit=50)

        return {
            "gateway": {
                "gateway_name": settings.GATEWAY_DEVICE_NAME,
                "cloud_connected": cloud_connected,
                "outbox_count": outbox_count,
                "runner_mode": self.runner_mode(),
            },
            "rooms": enriched_rooms,
            "selected_room_id": target_room,
            "active_room_history": history,
            "events": events,
            "event_stats": event_stats,
            "commands": commands,
        }


def create_app(db: Optional[DatabaseManager] = None, auto_start_embedded: bool = True) -> Starlette:
    """Create configured Starlette ASGI app for the Unslopped Local Web UI."""
    runtime = LocalWebRuntime(db=db, auto_start_embedded=auto_start_embedded)

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        runtime.startup()
        try:
            yield
        finally:
            runtime.shutdown()

    async def index(_request: Request) -> FileResponse:
        return FileResponse(os.path.join(STATIC_DIR, "index.html"))

    async def get_state(request: Request) -> JSONResponse:
        q = request.query_params
        ack_raw = q.get("event_ack")
        ack_filter: Optional[bool] = None
        if ack_raw == "1":
            ack_filter = True
        elif ack_raw == "0":
            ack_filter = False
        payload = runtime.build_state_payload(
            room_id=q.get("room_id"),
            event_room=q.get("event_room"),
            event_severity=q.get("event_severity"),
            event_ack=ack_filter,
        )
        return JSONResponse(payload)

    async def add_room(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            created = runtime.db.create_simulated_room(
                room_id=str(body.get("room_id", "")),
                display_name=str(body.get("display_name", "")),
                profile=str(body.get("profile", "living_room")),
                temp_threshold=float(body.get("temp_threshold", settings.TEMP_HIGH_THRESHOLD)),
                temp_hysteresis=float(body.get("temp_hysteresis", settings.TEMP_HYSTERESIS)),
                light_threshold=int(body.get("light_threshold", settings.LIGHT_LOW_THRESHOLD)),
            )
            if runtime.embedded_orch is not None:
                runtime.embedded_orch._sync_registered_rooms()
            return JSONResponse({"status": "created", "room": created}, status_code=201)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"error": f"Failed to add room: {exc}"}, status_code=400)

    async def remove_room(request: Request) -> JSONResponse:
        room_id = urllib.parse.unquote(request.path_params["room_id"])
        try:
            deleted = runtime.db.delete_room(room_id)
            if not deleted:
                return JSONResponse({"error": f"Room '{room_id}' not found."}, status_code=404)
            if runtime.embedded_orch is not None:
                runtime.embedded_orch._sync_registered_rooms()
            return JSONResponse({"status": "deleted", "room_id": room_id})
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def send_room_command(request: Request) -> JSONResponse:
        room_id = urllib.parse.unquote(request.path_params["room_id"])
        room = runtime.db.get_room(room_id)
        if not room:
            return JSONResponse({"error": f"Room '{room_id}' not found."}, status_code=404)
        try:
            body = await request.json()
            method = str(body.get("method", ""))
            params = body.get("params")
            cmd_row_id = runtime.db.enqueue_ui_command(
                room_id=room_id,
                method=method,
                params=params,
                origin="local_web",
            )
            if runtime.embedded_orch is not None:
                runtime.embedded_orch._process_ui_command_queue()
            return JSONResponse({"status": "queued", "ui_command_id": cmd_row_id})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def ack_single_event(request: Request) -> JSONResponse:
        event_id = int(request.path_params["event_id"])
        note = ""
        try:
            body = await request.json()
            note = str(body.get("note", ""))
        except Exception:
            pass
        ok = runtime.db.acknowledge_event(event_id, note=note)
        if not ok:
            return JSONResponse({"error": "Event not found."}, status_code=404)
        return JSONResponse({"status": "acknowledged", "id": event_id})

    async def ack_all_events(request: Request) -> JSONResponse:
        room_id = request.query_params.get("room_id")
        count = runtime.db.acknowledge_all(room_id=room_id)
        return JSONResponse({"status": "ok", "acknowledged_count": count})

    async def export_events_csv(request: Request) -> Response:
        room_id = request.query_params.get("room_id")
        csv_data = runtime.db.export_events_csv(room_id=room_id)
        return PlainTextResponse(
            content=csv_data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="smartroom_events.csv"'},
        )

    routes = [
        Route("/", index, methods=["GET"]),
        Route("/api/state", get_state, methods=["GET"]),
        Route("/api/rooms", add_room, methods=["POST"]),
        Route("/api/rooms/{room_id}", remove_room, methods=["DELETE"]),
        Route("/api/rooms/{room_id}/command", send_room_command, methods=["POST"]),
        Route("/api/events/ack-all", ack_all_events, methods=["POST"]),
        Route("/api/events/{event_id:int}/ack", ack_single_event, methods=["POST"]),
        Route("/api/events/export.csv", export_events_csv, methods=["GET"]),
        Mount("/static", app=StaticFiles(directory=STATIC_DIR), name="static"),
    ]
    app = Starlette(debug=False, routes=routes, lifespan=lifespan)
    app.state.runtime = runtime
    return app


def run_server(host: str = settings.WEB_HOST, port: int = settings.WEB_PORT) -> None:
    app = create_app()
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    run_server()
