from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.infrastructure.voice.wake_word_adapter import get_wake_word_adapter

logger = logging.getLogger("GENESIS.ws.wake")

router = APIRouter(tags=["WakeWord"])


@router.websocket("/ws/wake")
async def websocket_wake(websocket: WebSocket) -> None:
    await websocket.accept()
    adapter = get_wake_word_adapter()
    available = adapter.is_available

    await websocket.send_json(
        {
            "type": "ready",
            "available": available,
            "wake_words": adapter.wake_words,
        }
    )

    if not available:
        await websocket.close(code=1000, reason="Vosk wake word model unavailable")
        return

    session = adapter.create_session()
    if session is None:
        await websocket.close(code=1000, reason="Unable to initialize wake session")
        return

    try:
        while True:
            pcm_chunk = await websocket.receive_bytes()
            detection = await asyncio.to_thread(session.process_pcm_chunk, pcm_chunk)
            if detection is not None:
                await websocket.send_json(
                    {
                        "type": "wake_detected",
                        "keyword": detection["keyword"],
                        "transcript": detection["transcript"],
                    }
                )
    except WebSocketDisconnect:
        logger.debug("Cliente desconectado de /ws/wake.")
    except Exception as exc:
        logger.warning("Error inesperado en /ws/wake: %s", exc)
        try:
            await websocket.close(code=1011, reason="Internal wake stream error")
        except Exception:
            pass
