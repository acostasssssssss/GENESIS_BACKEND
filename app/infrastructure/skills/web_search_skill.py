import html
import logging
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from app.domain.ports.skills import BaseSkillPort, SkillContext
from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)

MAX_SNIPPET_CHARS = 220
MAX_TOTAL_CHARS = 1400
DDG_HTML_URL = "https://html.duckduckgo.com/html/"
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _clean_text(raw: str, max_len: int = MAX_SNIPPET_CHARS) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", raw or "")
    unescaped = html.unescape(no_tags)
    collapsed = re.sub(r"\s+", " ", unescaped).strip()
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _extract_ddg_url(raw_href: str) -> str:
    href = html.unescape(raw_href or "").strip()
    if "uddg=" in href:
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    return href


def _parse_ddg_html(page_html: str, max_results: int) -> list[dict[str, str]]:
    title_matches = list(
        re.finditer(
            r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>',
            page_html,
            flags=re.IGNORECASE,
        )
    )
    snippet_matches = list(
        re.finditer(
            r'<(?:a|div|span)[^>]*class="[^"]*result__snippet[^"]*"[^>]*>([\s\S]*?)</(?:a|div|span)>',
            page_html,
            flags=re.IGNORECASE,
        )
    )

    results: list[dict[str, str]] = []
    for idx, match in enumerate(title_matches[:max_results]):
        url = _extract_ddg_url(match.group(1))
        title = _clean_text(match.group(2), max_len=120)
        raw_snippet = snippet_matches[idx].group(1) if idx < len(snippet_matches) else ""
        snippet = _clean_text(raw_snippet, max_len=MAX_SNIPPET_CHARS)
        if title or snippet:
            results.append(
                {
                    "title": title,
                    "url": url,
                    "snippet": snippet,
                }
            )
    return results


def _enforce_total_budget(
    payload: dict[str, Any],
    max_total_chars: int = MAX_TOTAL_CHARS,
) -> dict[str, Any]:
    """Recorta resultados para no exceder el presupuesto total de caracteres hacia el LLM."""
    budget = max_total_chars
    answer = payload.get("answer")
    if isinstance(answer, str) and answer:
        answer = _clean_text(answer, max_len=360)
        payload["answer"] = answer
        budget -= len(answer)

    trimmed_results: list[dict[str, str]] = []
    for item in payload.get("results", []):
        title = _clean_text(str(item.get("title", "")), max_len=100)
        url = str(item.get("url", ""))[:180]
        snippet = _clean_text(str(item.get("snippet", "")), max_len=MAX_SNIPPET_CHARS)
        entry_cost = len(title) + len(url) + len(snippet) + 20
        if trimmed_results and budget - entry_cost < 0:
            break
        trimmed_results.append({"title": title, "url": url, "snippet": snippet})
        budget -= entry_cost

    payload["results"] = trimmed_results
    return payload


class WebSearchSkill(BaseSkillPort):
    name = "web_search"
    description = (
        "Busca información actualizada en internet (noticias, clima, precios, resultados, "
        "eventos recientes o datos que cambian en el tiempo) y devuelve resúmenes breves."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Consulta clara y concisa para buscar en internet.",
            },
            "max_results": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5,
                "description": "Número máximo de resultados (1 a 5, por defecto 3).",
            },
        },
        "required": ["query"],
    }

    async def _search_tavily(
        self,
        query: str,
        max_results: int,
        api_key: str,
        timeout: float,
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                TAVILY_SEARCH_URL,
                json={
                    "api_key": api_key,
                    "query": query,
                    "search_depth": "basic",
                    "max_results": max_results,
                    "include_answer": True,
                },
            )
            response.raise_for_status()
            data = response.json()

        results = [
            {
                "title": str(item.get("title", "")),
                "url": str(item.get("url", "")),
                "snippet": str(item.get("content", "")),
            }
            for item in (data.get("results") or [])[:max_results]
        ]
        payload: dict[str, Any] = {
            "provider": "tavily",
            "query": query,
            "answer": str(data.get("answer") or ""),
            "results": results,
        }
        return _enforce_total_budget(payload)

    async def _search_duckduckgo(
        self,
        query: str,
        max_results: int,
        timeout: float,
    ) -> dict[str, Any]:
        headers = {"User-Agent": DEFAULT_USER_AGENT}
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
        ) as client:
            response = await client.post(
                DDG_HTML_URL,
                data={"q": query},
                headers=headers,
            )
            response.raise_for_status()
            page_html = response.text

        results = _parse_ddg_html(page_html, max_results=max_results)
        html_lower = (page_html or "").lower()
        anti_bot_markers = ("anomaly-modal", "captcha", "bot")
        is_anti_bot = response.status_code == 202 or (
            not results and any(marker in html_lower for marker in anti_bot_markers)
        )
        if is_anti_bot:
            logger.warning(
                "Posible bloqueo anti-bot de DuckDuckGo (HTTP %s, 0 resultados) para query=%r. "
                "En despliegues nube (Render/cloud), configura TAVILY_API_KEY para búsqueda web fiable.",
                response.status_code,
                query,
            )
            return {
                "provider": "duckduckgo",
                "query": query,
                "error": (
                    "DuckDuckGo bloqueó temporalmente la consulta desde este servidor (reto anti-bot). "
                    "Configura TAVILY_API_KEY para garantizar búsqueda web fiable en la nube."
                ),
                "results": [],
            }

        payload: dict[str, Any] = {
            "provider": "duckduckgo",
            "query": query,
            "results": results,
        }
        return _enforce_total_budget(payload)

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        query = str(kwargs.get("query") or "").strip()
        if not query:
            return {"error": "La consulta de búsqueda ('query') está vacía."}

        raw_max = kwargs.get("max_results", 3)
        try:
            max_results = max(1, min(5, int(raw_max)))
        except (TypeError, ValueError):
            max_results = 3

        timeout = float(settings.WEB_SEARCH_TIMEOUT_SECONDS)
        tavily_key = (settings.TAVILY_API_KEY or "").strip()

        try:
            if tavily_key:
                return await self._search_tavily(query, max_results, tavily_key, timeout)
            return await self._search_duckduckgo(query, max_results, timeout)
        except httpx.TimeoutException:
            logger.warning("Timeout (%ss) en web_search para query=%r", timeout, query)
            return {
                "error": "La búsqueda en internet tardó demasiado y se agotó el tiempo de espera.",
                "query": query,
                "results": [],
            }
        except Exception as exc:
            logger.warning("Error en web_search para query=%r: %s", query, exc)
            return {
                "error": "No fue posible consultar internet en este momento.",
                "query": query,
                "results": [],
            }
