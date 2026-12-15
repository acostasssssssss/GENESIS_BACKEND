import asyncio
from contextlib import asynccontextmanager
import logging
import secrets

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.infrastructure.config.settings import Settings, settings
from app.infrastructure.mcp import mcp_bridge
from app.infrastructure.persistence.sqlalchemy.database import get_engine
from app.infrastructure.persistence.sqlalchemy.repositories import (
    ensure_memory_table_columns,
)
from app.infrastructure.runtime.keep_alive import keep_alive_loop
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

_TAURI_ORIGINS = ("http://tauri.localhost", "tauri://localhost")


def _build_lifespan(cfg: Settings):
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        logger.info(
            "Iniciando %s v%s (%s | mode=%s)",
            cfg.APP_NAME,
            cfg.APP_VERSION,
            cfg.ENVIRONMENT,
            cfg.genesis_mode,
        )
        if cfg.DATABASE_URL.strip():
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

        keep_alive_task: asyncio.Task[None] | None = None
        keep_alive_url = (cfg.KEEP_ALIVE_URL or "").strip()
        if cfg.KEEP_ALIVE_ENABLED and keep_alive_url:
            effective_interval = max(1, int(cfg.KEEP_ALIVE_INTERVAL_MINUTES))
            keep_alive_task = asyncio.create_task(
                keep_alive_loop(keep_alive_url, effective_interval),
                name="genesis-keep-alive",
            )
            logger.info(
                "Keep-alive activo hacia %s/health cada %d min",
                keep_alive_url.rstrip("/"),
                effective_interval,
            )

        try:
            yield
        finally:
            if keep_alive_task is not None:
                keep_alive_task.cancel()
                try:
                    await keep_alive_task
                except asyncio.CancelledError:
                    pass
            await mcp_bridge.shutdown()
            logger.info("Apagando %s...", cfg.APP_NAME)

    return lifespan


def create_app(app_settings: Settings | None = None) -> FastAPI:
    cfg = app_settings or settings

    docs_username = (cfg.DOCS_USERNAME or "").strip()
    docs_password = (cfg.DOCS_PASSWORD or "").strip()
    has_docs_auth = bool(docs_username and docs_password)
    disable_default_docs = has_docs_auth or (cfg.genesis_mode == "cloud")

    fastapi_kwargs: dict[str, object] = {
        "title": cfg.APP_NAME,
        "version": cfg.APP_VERSION,
        "lifespan": _build_lifespan(cfg),
    }
    if disable_default_docs:
        fastapi_kwargs.update(
            {
                "docs_url": None,
                "redoc_url": None,
                "openapi_url": None,
            }
        )

    application = FastAPI(**fastapi_kwargs)

    cors_origins = list(dict.fromkeys([*cfg.cors_origins_list, *_TAURI_ORIGINS]))
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(health.router)
    application.include_router(chat.router)
    application.include_router(ws.router)
    application.include_router(wake_ws.router)
    application.include_router(telegram.router)
    application.include_router(voice.router)
    application.include_router(voice.api_router)
    application.include_router(memory.router)

    @application.get("/", tags=["Root"])
    async def root() -> dict[str, str]:
        return {"message": "GENESIS Core online", "docs": "/docs"}

    if has_docs_auth:
        docs_security = HTTPBasic()

        def verify_docs_credentials(
            credentials: HTTPBasicCredentials = Depends(docs_security),
        ) -> str:
            valid_user = secrets.compare_digest(
                credentials.username.encode("utf-8"),
                docs_username.encode("utf-8"),
            )
            valid_pass = secrets.compare_digest(
                credentials.password.encode("utf-8"),
                docs_password.encode("utf-8"),
            )
            if not (valid_user and valid_pass):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Credenciales inválidas para acceder a la documentación.",
                    headers={"WWW-Authenticate": "Basic"},
                )
            return credentials.username

        @application.get("/docs", include_in_schema=False)
        async def custom_swagger_ui(
            _user: str = Depends(verify_docs_credentials),
        ):
            return get_swagger_ui_html(
                openapi_url="/openapi.json",
                title=f"{application.title} - Docs",
            )

        @application.get("/redoc", include_in_schema=False)
        async def custom_redoc_ui(
            _user: str = Depends(verify_docs_credentials),
        ):
            return get_redoc_html(
                openapi_url="/openapi.json",
                title=f"{application.title} - ReDoc",
            )

        @application.get("/openapi.json", include_in_schema=False)
        async def custom_openapi_json(
            _user: str = Depends(verify_docs_credentials),
        ) -> JSONResponse:
            return JSONResponse(application.openapi())

    return application


app = create_app()
