from __future__ import annotations

import re
from typing import Any
import unicodedata

_CORE_TOOLS: frozenset[str] = frozenset(
    {
        "save_memory_fact",
        "delete_memory_fact",
        "get_system_info",
    }
)

_OS_FILES_TOOLS: frozenset[str] = frozenset(
    {
        "os_create_folder",
        "os_list_directory",
        "os_rename_or_move",
        "os_open_in_explorer",
        "os_delete_path",
        "list_sandbox_directory",
        "create_sandbox_item",
    }
)

_BROWSER_MEDIA_TOOLS: frozenset[str] = frozenset(
    {
        "browser_open_url",
        "browser_play_youtube",
        "open_url",
        "open_application",
    }
)

_WEB_SEARCH_TOOLS: frozenset[str] = frozenset({"web_search"})

_DEV_CONSOLE_TOOLS: frozenset[str] = frozenset(
    {
        "dev_register_project",
        "dev_list_projects",
        "dev_run_command",
        "dev_run_cli_agent",
        "dev_cli_job_status",
        "dev_get_last_output",
    }
)

_SCREEN_VISION_TOOLS: frozenset[str] = frozenset({"screen_capture_and_analyze"})

_GIT_LOCAL_TOOLS: frozenset[str] = frozenset(
    {
        "dev_git_inspect",
        "dev_git_execute",
    }
)

_GMAIL_KEYWORDS: tuple[str, ...] = (
    "correo",
    "correos",
    "email",
    "emails",
    "gmail",
    "bandeja",
    "remitente",
    "borrador",
    "borradores",
    "asunto",
    "mensaje enviado",
    "protocolo_bienvenida",
)

_OS_FILES_KEYWORDS: tuple[str, ...] = (
    "carpeta",
    "carpetas",
    "directorio",
    "directorios",
    "archivo",
    "archivos",
    "escritorio",
    "desktop",
    "documentos",
    "descargas",
    "explorador",
    "renombrar",
    "renombra",
    "mover",
    "mueve",
    "borrar archivo",
    "borrar carpeta",
    "elimina la carpeta",
    "eliminar carpeta",
    "elimina el archivo",
)

_BROWSER_MEDIA_KEYWORDS: tuple[str, ...] = (
    "youtube",
    "video",
    "videos",
    "musica",
    "cancion",
    "canciones",
    "reproducir",
    "reproduce",
    "pon ",
    "ponme",
    "navegador",
    "brave",
    "chrome",
    "edge",
    "abrir pagina",
    "abre la pagina",
    "pagina web",
    "sitio web",
    "link",
    "enlace",
    "url",
    "http",
    ".com",
    ".org",
    ".net",
)

_WEB_SEARCH_KEYWORDS: tuple[str, ...] = (
    "clima",
    "tiempo",
    "temperatura",
    "noticias",
    "noticia",
    "busca",
    "buscar",
    "investiga",
    "internet",
    "precio",
    "hoy",
    "quien es",
    "que es",
    "protocolo_bienvenida",
)

_DEV_CONSOLE_KEYWORDS: tuple[str, ...] = (
    "proyecto",
    "proyectos",
    "consola",
    "terminal",
    "cmd",
    "powershell",
    "comando",
    "comandos",
    "ejecuta",
    "corre",
    "test",
    "tests",
    "pytest",
    "unittest",
    "npm",
    "cargo",
    "git",
    "build",
    "compila",
    "agente",
    "gemini",
    "ag ",
    "agy",
    "prompt",
    "resumen",
    "salida",
    "error",
    "como va",
    "termino",
    "informe",
    "reporte",
    "estado del agente",
)

_SCREEN_VISION_KEYWORDS: tuple[str, ...] = (
    "pantalla",
    "mira mi pantalla",
    "que ves",
    "mira esto",
    "captura",
    "screenshot",
    "error en pantalla",
    "lee la terminal",
    "lee esto",
    "ventana",
    "monitor",
    "que dice ahi",
)

_GITHUB_KEYWORDS: tuple[str, ...] = (
    "github",
    "repositorio",
    "repositorios",
    "repos ",
    "repo ",
    "pull request",
    "pull requests",
    "pr ",
    "prs ",
    "rama",
    "ramas",
    "branch",
    "branches",
    "master",
    "deployment",
    "workflow",
    "workflows",
    "actions",
    "github actions",
    "commit",
    "commits",
    "issue",
    "issues",
    "merge",
)

_GIT_LOCAL_KEYWORDS: tuple[str, ...] = (
    "git ",
    "rama",
    "ramas",
    "branch",
    "branches",
    "commit",
    "commits",
    "push",
    "git pull",
    "haz pull",
    "hacer pull",
    "status",
    "diff",
    "checkout",
    "cambios locales",
    "subir cambios",
    "sube los cambios",
    "master",
    "deployment",
)

_GIT_LOCAL_EXCLUSIVE_SIGNALS: tuple[str, ...] = (
    "local",
    "en mi pc",
    "git status",
    "git diff",
    "git pull",
    "checkout",
    "push",
)

_GITHUB_CLOUD_EXCLUSIVE_SIGNALS: tuple[str, ...] = (
    "github",
    "pull request",
    "pull requests",
    "pr ",
    "prs ",
    "actions",
    "workflow",
    "workflows",
    "issue",
    "issues",
    "repositorios privados",
)


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    without_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    cleaned = re.sub(r"[^\w\s./:-]", " ", without_accents)
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_tool_name(tool: Any) -> str:
    if isinstance(tool, dict):
        if "name" in tool:
            return str(tool["name"])
        fn = tool.get("function")
        if isinstance(fn, dict) and "name" in fn:
            return str(fn["name"])
        return ""
    return str(getattr(tool, "name", "") or "")


def _extract_message_content(msg: Any) -> str:
    if isinstance(msg, dict):
        return str(msg.get("content", "") or "")
    return str(getattr(msg, "content", "") or "")


def classify_tool_group(tool_name: str) -> str:
    name = (tool_name or "").strip()
    if name.startswith("mcp_gmail_"):
        return "gmail"
    if name.startswith("mcp_github_"):
        return "mcp_github"
    if name in _OS_FILES_TOOLS:
        return "os_files"
    if name in _BROWSER_MEDIA_TOOLS:
        return "browser_media"
    if name in _WEB_SEARCH_TOOLS:
        return "web_search"
    if name in _DEV_CONSOLE_TOOLS:
        return "dev_console"
    if name in _SCREEN_VISION_TOOLS:
        return "screen_vision"
    if name in _GIT_LOCAL_TOOLS:
        return "git_local"
    if name in _CORE_TOOLS:
        return "core"
    return "other"


def _matches_any(normalized_text: str, keywords: tuple[str, ...]) -> bool:
    padded = f" {normalized_text} "
    for kw in keywords:
        if kw.endswith(" "):
            if f" {kw}" in padded:
                return True
        elif kw in normalized_text:
            return True
    return False


def select_tools_with_groups(
    user_message: str,
    recent_messages: list[Any],
    all_tools: list[Any],
    has_pending_confirmation: bool = False,
) -> tuple[list[Any], list[str]]:
    """Selecciona solo los grupos de herramientas relevantes para el turno actual."""
    if not all_tools:
        return [], []

    context_parts = [_extract_message_content(m) for m in (recent_messages or [])[-2:]]
    context_parts.append(user_message or "")
    combined_norm = _normalize(" ".join(p for p in context_parts if p))

    active_groups: set[str] = {"core"}

    if _matches_any(combined_norm, _GMAIL_KEYWORDS):
        active_groups.add("gmail")

    if _matches_any(combined_norm, _OS_FILES_KEYWORDS):
        active_groups.add("os_files")

    if _matches_any(combined_norm, _BROWSER_MEDIA_KEYWORDS):
        active_groups.add("browser_media")

    if _matches_any(combined_norm, _DEV_CONSOLE_KEYWORDS):
        active_groups.add("dev_console")

    if _matches_any(combined_norm, _SCREEN_VISION_KEYWORDS):
        active_groups.add("screen_vision")

    if _matches_any(combined_norm, _GITHUB_KEYWORDS):
        active_groups.add("mcp_github")

    if _matches_any(combined_norm, _GIT_LOCAL_KEYWORDS) or re.search(
        r"\bpull\b(?!\s+request)", combined_norm
    ):
        active_groups.add("git_local")

    # Desempate git_local vs mcp_github cuando la intención es inequívoca
    if "git_local" in active_groups and "mcp_github" in active_groups:
        has_local_signal = _matches_any(
            combined_norm, _GIT_LOCAL_EXCLUSIVE_SIGNALS
        ) or bool(re.search(r"\bpull\b(?!\s+request)", combined_norm))
        has_cloud_signal = _matches_any(combined_norm, _GITHUB_CLOUD_EXCLUSIVE_SIGNALS)
        if has_local_signal and not has_cloud_signal:
            active_groups.discard("mcp_github")
        elif has_cloud_signal and not has_local_signal:
            active_groups.discard("git_local")

    specific_activated = bool(
        active_groups.intersection(
            {
                "gmail",
                "mcp_github",
                "os_files",
                "browser_media",
                "dev_console",
                "git_local",
                "screen_vision",
            }
        )
    )
    if _matches_any(combined_norm, _WEB_SEARCH_KEYWORDS) or not specific_activated:
        active_groups.add("web_search")

    if has_pending_confirmation:
        active_groups.update({"gmail", "os_files", "dev_console"})

    selected: list[Any] = []
    present_groups: list[str] = []
    seen_groups: set[str] = set()

    for tool in all_tools:
        group = classify_tool_group(_extract_tool_name(tool))
        if group in active_groups:
            selected.append(tool)
            if group not in seen_groups:
                seen_groups.add(group)
                present_groups.append(group)

    return selected, present_groups


def select_tools_for_turn(
    user_message: str,
    recent_messages: list[Any],
    all_tools: list[Any],
    has_pending_confirmation: bool = False,
) -> list[Any]:
    selected, _ = select_tools_with_groups(
        user_message=user_message,
        recent_messages=recent_messages,
        all_tools=all_tools,
        has_pending_confirmation=has_pending_confirmation,
    )
    return selected
