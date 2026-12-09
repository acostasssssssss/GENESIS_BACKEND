from app.infrastructure.tts.edge_tts_adapter import EdgeTTSAdapter, edge_tts_adapter
from app.infrastructure.tts.elevenlabs_tts_adapter import (
    ElevenLabsTTSAdapter,
    FallbackTTSAdapter,
)

elevenlabs_tts_adapter = ElevenLabsTTSAdapter()
hybrid_tts_adapter = FallbackTTSAdapter(
    primary=elevenlabs_tts_adapter,
    fallback=edge_tts_adapter,
)

__all__ = [
    "EdgeTTSAdapter",
    "ElevenLabsTTSAdapter",
    "FallbackTTSAdapter",
    "edge_tts_adapter",
    "elevenlabs_tts_adapter",
    "hybrid_tts_adapter",
]
