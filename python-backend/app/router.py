import asyncio
import logging
from datetime import datetime, timezone
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from .realtime_client import RealtimeClient
from .transcript_store import TranscriptStore

logger = logging.getLogger(__name__)

router = APIRouter(tags=["voice"])
store = TranscriptStore()


# ------------------------------------------------------------------
# WebSocket — real-time call bridge
# ------------------------------------------------------------------

@router.websocket("/ws/call/{call_id}")
async def voice_call(websocket: WebSocket, call_id: str) -> None:
   
    await websocket.accept()
   
    call_start = datetime.now(timezone.utc)
   
    logger.info("[%s] Call started at %s", call_id, call_start.isoformat())

    await store.create_call(call_id, call_start)

    async def _forward_audio(audio_bytes: bytes) -> None:
        await websocket.send_bytes(audio_bytes)

    client = RealtimeClient(
        call_id=call_id,
        call_start_time=call_start,
        store=store,
        send_audio_to_client=_forward_audio,
    )

    try:
        await client.connect()
    except Exception as exc:
        logger.error("[%s] Failed to connect to OpenAI Realtime API: %s", call_id, exc)
        await websocket.close(code=1011)
        return

    openai_task = asyncio.create_task(client.run_event_loop())

    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                logger.info("[%s] Client disconnected", call_id)
                break
            if "bytes" in message and message["bytes"] is not None:
                await client.send_audio(message["bytes"])
            # text frames (control messages) are ignored
    except WebSocketDisconnect:
        logger.info("[%s] Client disconnected", call_id)
    except Exception as exc:
        logger.error("[%s] Unexpected WebSocket error: %s", call_id, exc)
    finally:
        openai_task.cancel()
        try:
            await openai_task
        except asyncio.CancelledError:
            pass
        await client.close()
        duration_ms = int((datetime.now(timezone.utc) - call_start).total_seconds() * 1000)
        await store.finalize_call(call_id, duration_ms)
        logger.info("[%s] Call ended — duration=%dms", call_id, duration_ms)

