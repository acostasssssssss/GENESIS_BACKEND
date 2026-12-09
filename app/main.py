from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.infrastructure.config.settings import settings
from app.infrastructure.mcp import mcp_bridge
from app.infrastructure.persistence.sqlalchemy.database import get_engine
from app.infrastructure.persistence.sqlalchemy.repositories import (
    ensure_memory_table_columns,
)
from app.infrastructure.skills import default_skill_registry
from app.presentation.api.routers import (
    chat,
    health,
    memory,
    telegram,
    voice,
    wake_ws,
    ws,
)

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(settings.APP_NAME)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        "Iniciando %s v%s (%s | mode=%s)",
        settings.APP_NAME,
        settings.APP_VERSION,
        settings.ENVIRONMENT,
        settings.genesis_mode,
    )
    if settings.DATABASE_URL.strip():
        try:
            added_cols = await ensure_memory_table_columns(get_engine())
            if added_cols:
                logger.info(
                    "Auto-migración memory_facts completada: +%s",
                    ", ".join(added_cols),
                )
        except Exception as exc:
            logger.debug("Auto-migración inicial omitida: %s", exc)
    mcp_skills = await mcp_bridge.startup(default_skill_registry)
    if mcp_skills:
        logger.info("Skills MCP activas: %s", ", ".join(mcp_skills))
    yield
    await mcp_bridge.shutdown()
    logger.info("Apagando %s...", settings.APP_NAME)


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

_TAURI_ORIGINS = ("http://tauri.localhost", "tauri://localhost")
_cors_origins = list(dict.fromkeys([*settings.cors_origins_list, *_TAURI_ORIGINS]))

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(chat.router)
app.include_router(ws.router)
app.include_router(wake_ws.router)
app.include_router(telegram.router)
app.include_router(voice.router)
app.include_router(voice.api_router)
app.include_router(memory.router)


@app.get("/", tags=["Root"])
async def root() -> dict[str, str]:
    return {"message": "GENESIS Core online", "docs": "/docs"}
