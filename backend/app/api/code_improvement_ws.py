"""
WebSocket stream for Code Improvement Studio sessions.

Separate from app/api/websocket.py (the analysis stream is untouched):
  - endpoint  /ws/code-improvement/{session_id}?token=<JWT>
  - requires a valid token for the session's owner (closes with 4401 / 4404 otherwise)
  - Redis pub/sub channel  code-improvement:{session_id}
  - when Redis is unavailable, events from the background worker thread are delivered
    to the event loop with run_coroutine_threadsafe (single-process fallback)

Live events are a convenience; the database remains the source of truth and clients
re-fetch state over REST on (re)connect.
"""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import get_db
from app.models.code_improvement import CodeImprovementSession
from app.services.auth_service import decode_access_token

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Code Improvement WebSocket"])

CHANNEL_PREFIX = "code-improvement:"


class _Manager:
    def __init__(self) -> None:
        self._active: dict[str, set[WebSocket]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, ws: WebSocket, session_id: str) -> None:
        await ws.accept()
        self.loop = asyncio.get_running_loop()
        self._active.setdefault(session_id, set()).add(ws)

    def disconnect(self, ws: WebSocket, session_id: str) -> None:
        sockets = self._active.get(session_id, set())
        sockets.discard(ws)
        if not sockets:
            self._active.pop(session_id, None)

    async def broadcast(self, session_id: str, message: dict) -> None:
        for ws in list(self._active.get(session_id, set())):
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect(ws, session_id)


manager = _Manager()


@router.websocket("/ws/code-improvement/{session_id}")
async def code_improvement_websocket(
    websocket: WebSocket,
    session_id: str,
    token: str = Query(default=""),
    db: Session = Depends(get_db),
):
    payload = decode_access_token(token) if token else None
    user_id = (payload or {}).get("sub")
    if not user_id:
        await websocket.close(code=4401)
        return
    owned = db.query(CodeImprovementSession.id).filter(
        CodeImprovementSession.id == session_id, CodeImprovementSession.user_id == user_id).first()
    db.rollback()  # release the pooled connection; the socket may stay open for minutes
    if not owned:
        await websocket.close(code=4404)
        return

    await manager.connect(websocket, session_id)
    await websocket.send_json({"type": "connected", "session_id": session_id,
                               "message": "Connected to code improvement stream"})
    redis = pubsub = None
    try:
        try:
            from redis.asyncio import Redis as AsyncRedis
            redis = AsyncRedis.from_url(settings.redis_url, decode_responses=True)
            await redis.ping()
            pubsub = redis.pubsub()
            await pubsub.subscribe(CHANNEL_PREFIX + session_id)
        except Exception as e:
            logger.warning("Redis unavailable for code-improvement stream (%s); using in-process delivery.", e)
            pubsub = None

        async def receive_until_disconnect():
            try:
                while True:
                    await websocket.receive_text()
            except WebSocketDisconnect:
                pass

        if pubsub is not None:
            async def forward():
                async for message in pubsub.listen():
                    if message.get("type") == "message":
                        try:
                            await websocket.send_json(json.loads(message["data"]))
                        except Exception:
                            return

            listener = asyncio.create_task(forward())
            await receive_until_disconnect()
            listener.cancel()
        else:
            await receive_until_disconnect()
    finally:
        if pubsub is not None:
            try:
                await pubsub.unsubscribe(CHANNEL_PREFIX + session_id)
                await pubsub.aclose()
            except Exception:
                pass
        if redis is not None:
            try:
                await redis.aclose()
            except Exception:
                pass
        manager.disconnect(websocket, session_id)


def publish_code_event_sync(session_id: str, event: dict) -> None:
    """Publish from the background worker thread. Never raises."""
    event = {**event, "session_id": session_id}
    try:
        import redis as sync_redis
        r = sync_redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=2)
        try:
            r.publish(CHANNEL_PREFIX + session_id, json.dumps(event, default=str))
            return
        finally:
            r.close()
    except Exception:
        pass
    loop = manager.loop
    if loop is not None and loop.is_running():
        try:
            asyncio.run_coroutine_threadsafe(manager.broadcast(session_id, event), loop)
        except Exception as e:
            logger.debug("in-process event delivery failed: %s", e)
