from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import quote_plus, urlparse
import webbrowser

import httpx

from app.domain.ports.skills import BaseSkillPort, SkillContext

logger = logging.getLogger(__name__)

_YOUTUBE_VIDEO_ID_RE = re.compile(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"')
_YOUTUBE_WATCH_RE = re.compile(r"watch\?v=([A-Za-z0-9_-]{11})")

_BROWSER_WINDOWS_CANDIDATES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "brave": (
        ("brave", "brave.exe"),
        (
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
    ),
    "chrome": (
        ("chrome", "chrome.exe"),
        (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
    ),
    "edge": (
        ("msedge", "msedge.exe"),
        (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
            r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
        ),
    ),
}


def resolve_browser_executable(browser: str) -> str | None:
    key = (browser or "default").strip().lower()
    if key in {"default", "predeterminado", ""}:
        return None
    if key in {"google chrome"}:
        key = "chrome"
    elif key in {"microsoft edge", "msedge"}:
        key = "edge"
    elif key in {"brave browser"}:
        key = "brave"

    spec = _BROWSER_WINDOWS_CANDIDATES.get(key)
    if spec is None:
        return None

    which_names, path_candidates = spec
    for cmd in which_names:
        found = shutil.which(cmd)
        if found:
            return found

    for raw_path in path_candidates:
        expanded = os.path.expandvars(raw_path)
        if Path(expanded).is_file():
            return expanded

    return None


def detect_installed_browsers() -> dict[str, str | None]:
    return {
        name: resolve_browser_executable(name)
        for name in ("brave", "chrome", "edge")
    }


def normalize_http_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise ValueError("Debes indicar una URL válida.")

    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError(
            "Solo se permiten URLs válidas con esquema http:// o https://."
        )
    return cleaned


def launch_url_in_browser(url: str, browser: str = "default") -> dict[str, Any]:
    requested = (browser or "default").strip().lower() or "default"
    executable = resolve_browser_executable(requested)

    if executable:
        subprocess.Popen(
            [executable, url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {
            "status": "ok",
            "url": url,
            "browser_used": requested,
            "executable": executable,
            "fallback_used": False,
        }

    webbrowser.open(url)
    return {
        "status": "ok",
        "url": url,
        "browser_used": "default",
        "requested_browser": requested,
        "fallback_used": requested not in {"default", "predeterminado", ""},
    }


def extract_first_youtube_video_id(html: str) -> str | None:
    match = _YOUTUBE_VIDEO_ID_RE.search(html or "")
    if match:
        return match.group(1)
    watch_match = _YOUTUBE_WATCH_RE.search(html or "")
    if watch_match:
        return watch_match.group(1)
    return None


class BrowserOpenUrlSkill(BaseSkillPort):
    name = "browser_open_url"
    description = (
        "Abre una página web o enlace en el navegador solicitado (brave, chrome, edge o default)."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "URL de la página web a abrir (ej. 'https://github.com' o 'youtube.com').",
            },
            "browser": {
                "type": "string",
                "enum": ["default", "brave", "chrome", "edge"],
                "description": "Navegador deseado (por defecto 'default').",
            },
        },
        "required": ["url"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_url = str(kwargs.get("url", "")).strip()
        browser = str(kwargs.get("browser", "default") or "default")
        try:
            normalized = normalize_http_url(raw_url)
            return launch_url_in_browser(normalized, browser=browser)
        except ValueError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            logger.exception("Error abriendo URL '%s' en '%s'", raw_url, browser)
            return {"error": f"No se pudo abrir la URL: {exc}"}


class BrowserPlayYoutubeSkill(BaseSkillPort):
    name = "browser_play_youtube"
    description = (
        "Busca y reproduce un video o música en YouTube en el navegador solicitado (brave, chrome, edge o default)."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Búsqueda de video, canción o artista en YouTube.",
            },
            "browser": {
                "type": "string",
                "enum": ["default", "brave", "chrome", "edge"],
                "description": "Navegador deseado (por defecto 'default').",
            },
            "direct_play": {
                "type": "boolean",
                "description": "Si es true, intenta abrir directamente el primer video encontrado.",
            },
        },
        "required": ["query"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        query = str(kwargs.get("query", "")).strip()
        browser = str(kwargs.get("browser", "default") or "default")
        direct_play = bool(kwargs.get("direct_play", True))

        if not query:
            return {"error": "Debes indicar qué buscar o reproducir en YouTube."}

        search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
        target_url = search_url
        mode = "search"

        if direct_play:
            try:
                async with httpx.AsyncClient(
                    timeout=5.0,
                    follow_redirects=True,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                ) as client:
                    response = await client.get(search_url)
                    if response.status_code == 200:
                        video_id = extract_first_youtube_video_id(response.text)
                        if video_id:
                            target_url = f"https://www.youtube.com/watch?v={video_id}"
                            mode = "direct_video"
            except Exception as exc:
                logger.debug(
                    "No se pudo resolver videoId directo en YouTube para '%s' (%s). Usando búsqueda.",
                    query,
                    type(exc).__name__,
                )

        try:
            launch_info = launch_url_in_browser(target_url, browser=browser)
            launch_info["query"] = query
            launch_info["mode"] = mode
            return launch_info
        except Exception as exc:
            logger.exception("Error abriendo YouTube para '%s'", query)
            return {"error": f"No se pudo abrir YouTube: {exc}"}
