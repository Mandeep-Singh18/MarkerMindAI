from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

router = APIRouter(prefix="/api/v1/live", tags=["live"])


@router.get("/snapshot")
async def live_snapshot(request: Request) -> dict:
    monitor = request.app.state.live_monitor
    snap = await monitor.get_snapshot()
    return snap.model_dump(mode="json")


@router.websocket("/stream")
async def live_stream(websocket: WebSocket) -> None:
    """Push throttled (1s) normalized live snapshots over WebSocket.

    Public market data only — never exposes secrets or order endpoints.
    """
    await websocket.accept()
    monitor = websocket.app.state.live_monitor
    try:
        while True:
            snap = await monitor.get_snapshot()
            await websocket.send_json(snap.model_dump(mode="json"))
            await asyncio.sleep(1.0)
    except (WebSocketDisconnect, asyncio.CancelledError):
        return
    except Exception:
        return
