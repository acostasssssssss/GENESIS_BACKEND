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
    }
)

_LOCAL_APPS_TOOLS: frozenset[str] = frozenset({"open_application"})

_LOCAL_FILES_TOOLS: frozenset[str] = frozenset({"read_local_file"})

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

_LOCAL_APPS_KEYWORDS: tuple[str, ...] = (
    "abre cmd",
    "abrir cmd",
    "abre el cmd",
    "abrir el cmd",
    "abre simbolo del sistema",
    "abrir simbolo del sistema",
    "abre una terminal",
    "abrir una terminal",
    "abrir terminal",
    "abre terminal",
    "abre la terminal",
    "abre powershell",
    "abrir powershell",
    "abre la consola",
    "abrir la consola",
    "abre consola",
    "abrir consola",
    "lanza una consola",
    "lanza consola",
    "lanza terminal",
    "lanza cmd",
    "lanza powershell",
    "inicia cmd",
    "inicia powershell",
    "inicia terminal",
    "abre vscode",
    "abrir vscode",
    "abre vs code",
    "abrir vs code",
    "abre visual studio",
    "abre spotify",
    "abrir spotify",
    "abre calculadora",
    "abrir calculadora",
    "abre bloc",
    "abrir bloc",
    "abre explorador",
    "abrir explorador",
    "abre aplicacion",
    "abrir aplicacion",
)

_LOCAL_FILES_KEYWORDS: tuple[str, ...] = (
    "lee el archivo",
    "leer archivo",
    "lee este archivo",
    "leer el documento",
    "lee el documento",
    "que dice el archivo",
    "que dice el readme",
    "revisa el archivo",
    "abre y lee",
    ".md",
    ".txt",
    ".py",
    ".json",
    ".yaml",
    ".yml",
    "readme",
    "hazlo_tuyo",
)

_DEV_EXECUTION_SIGNALS: tuple[str, ...] = (
    "pytest",
    "unittest",
    "npm",
    "cargo",
    "build",
    "compila",
    "agente",
    "gemini",
    "agy",
    "ag ",
    "prompt",
    "prom.md",
    "pron.md",
    "job",
    "informe",
    "reporte",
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
    "web",
    "google",
    "pagina",
    "sitio",
    "link",
    "enlace",
    "actualidad",
    "reciente",
    "ultimo",
    "ultimas",
    "cotizacion",
    "dolar",
    "euro",
    "bitcoin",
    "partido",
    "resultado",
    "cuanto cuesta",
    "quienes",
    "donde queda",
    "consulta en",
    "averigua",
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
    "corre ",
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


_GMAIL_EXPLICIT_WEB_SIGNALS: tuple[str, ...] = (
    "internet",
    "en la web",
    "google",
    "clima",
    "temperatura",
    "noticias",
    "noticia",
    "precio",
    "protocolo_bienvenida",
)

_GMAIL_EXPLICIT_DEV_CONSOLE_SIGNALS: tuple[str, ...] = (
    "consola",
    "terminal",
    "cmd",
    "powershell",
    "comando",
    "comandos",
    "ejecuta ",
    "corre ",
    "pytest",
    "unittest",
    "npm",
    "cargo",
    "build",
    "compila",
    "agente",
    "agy",
    "ag ",
)

_GMAIL_BOTH_ACCOUNTS_SIGNALS: tuple[str, ...] = (
    "ambas",
    "ambos",
    "dos cuentas",
    "las dos",
    "todas las cuentas",
    "todas mis cuentas",
    "todos mis correos",
)

_GMAIL_EASYMONEY_SIGNALS: tuple[str, ...] = (
    "easymoney",
    "easy money",
    "secundario",
    "secundaria",
    "prueba",
    "pruebas",
)

_GMAIL_PERSONAL_SIGNALS: tuple[str, ...] = (
    "personal",
    "principal",
    "acosta",
)

_CLI_AGENT_DIET_SIGNALS: tuple[str, ...] = (
    "gemini",
    "agy",
    "ag ",
    "cli",
    "agente",
    "prom.md",
    "pron.md",
    "prompt",
    "job",
)

_CLI_AGENT_ESSENTIAL_DEV_TOOLS: frozenset[str] = frozenset(
    {
        "dev_run_cli_agent",
        "dev_cli_job_status",
        "dev_list_projects",
        "dev_get_last_output",
        "dev_run_command",
    }
)

_CLI_AGENT_MIN_CORE_TOOLS: frozenset[str] = frozenset({"save_memory_fact"})


def _select_gmail_account_scope(
    user_norm: str,
    combined_norm: str,
    all_tools: list[Any],
) -> set[str] | None:
    """Determina qué prefijos de cuentas Gmail inyectar (None = sin restricción/todas)."""
    tool_names = [_extract_tool_name(t).strip().lower() for t in all_tools]
    has_personal = any(n.startswith("mcp_gmail_personal_") for n in tool_names)
    has_easymoney = any(n.startswith("mcp_gmail_easymoney_") for n in tool_names)

    # Si no hay configuración multi-cuenta (ej. legacy mcp_gmail_*), no filtrar por cuenta
    if not (has_personal or has_easymoney):
        return None

    # Evaluar primero el mensaje actual; si no especifica cuenta, revisar contexto reciente
    for text in (user_norm, combined_norm):
        if not text:
            continue
        wants_both = _matches_any(text, _GMAIL_BOTH_ACCOUNTS_SIGNALS)
        wants_easymoney = _matches_any(text, _GMAIL_EASYMONEY_SIGNALS)
        wants_personal = _matches_any(text, _GMAIL_PERSONAL_SIGNALS)

        if wants_both or (wants_easymoney and wants_personal):
            return None
        if wants_easymoney and has_easymoney:
            return {"mcp_gmail_easymoney_"}
        if wants_personal and has_personal:
            return {"mcp_gmail_personal_"}

    # Cuenta por defecto cuando el usuario pide correos sin especificar cuenta
    if has_personal:
        return {"mcp_gmail_personal_"}
    return None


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
    name = (tool_name or "").strip().lower()
    if name.startswith("mcp_gmail"):
        return "gmail"
    if name.startswith("mcp_github_"):
        return "mcp_github"
    if name in _OS_FILES_TOOLS:
        return "os_files"
    if name in _BROWSER_MEDIA_TOOLS:
        return "browser_media"
    if name in _LOCAL_APPS_TOOLS:
        return "local_apps"
    if name in _LOCAL_FILES_TOOLS:
        return "local_files"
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

    available_groups: set[str] = {
        classify_tool_group(_extract_tool_name(t)) for t in all_tools
    }

    context_parts = [_extract_message_content(m) for m in (recent_messages or [])[-2:]]
    context_parts.append(user_message or "")
    user_norm = _normalize(user_message or "")
    combined_norm = _normalize(" ".join(p for p in context_parts if p))

    active_groups: set[str] = {"core"}

    if _matches_any(combined_norm, _GMAIL_KEYWORDS):
        active_groups.add("gmail")

    if _matches_any(combined_norm, _OS_FILES_KEYWORDS):
        active_groups.add("os_files")

    if _matches_any(combined_norm, _BROWSER_MEDIA_KEYWORDS):
        active_groups.add("browser_media")

    local_apps_explicit = "local_apps" in available_groups and _matches_any(
        user_norm, _LOCAL_APPS_KEYWORDS
    )
    if local_apps_explicit or _matches_any(combined_norm, _LOCAL_APPS_KEYWORDS):
        active_groups.add("local_apps")

    local_files_explicit = "local_files" in available_groups and _matches_any(
        user_norm, _LOCAL_FILES_KEYWORDS
    )
    if local_files_explicit or _matches_any(combined_norm, _LOCAL_FILES_KEYWORDS):
        active_groups.add("local_files")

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

    # Filtrar grupos fantasma: conservar solo grupos que realmente existen en all_tools
    active_groups &= available_groups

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
                "local_apps",
                "local_files",
                "dev_console",
                "git_local",
                "screen_vision",
            }
        )
    )
    if "web_search" in available_groups and (
        _matches_any(combined_norm, _WEB_SEARCH_KEYWORDS)
        or not specific_activated
        or len(all_tools) <= 6
    ):
        active_groups.add("web_search")

    # Si el usuario pide explícitamente abrir una terminal/app visual o leer un archivo local
    # sin señales de ejecución automatizada/CLI, aislar dev_console para evitar ambigüedad y ahorrar TPM.
    if (local_apps_explicit or local_files_explicit) and not _matches_any(
        user_norm, _DEV_EXECUTION_SIGNALS
    ):
        active_groups.discard("dev_console")
        if not _matches_any(user_norm, _GMAIL_EXPLICIT_WEB_SIGNALS):
            active_groups.discard("web_search")

    # Dieta estricta de TPM en turnos de Gmail:
    # evita arrastrar web_search o dev_console por palabras ambiguas ("busca", "hoy", "resumen", "error")
    gmail_diet_active = "gmail" in active_groups
    if gmail_diet_active:
        if "web_search" in active_groups and not _matches_any(
            user_norm, _GMAIL_EXPLICIT_WEB_SIGNALS
        ):
            active_groups.discard("web_search")
        if "dev_console" in active_groups and not _matches_any(
            user_norm, _GMAIL_EXPLICIT_DEV_CONSOLE_SIGNALS
        ):
            active_groups.discard("dev_console")

    # Dieta estricta de TPM en turnos de Agente CLI (gemini / agy / prom.md / job):
    # evita cargar os_files (7 tools), browser_media o web_search innecesarios;
    # el agente CLI lee prom.md y edita archivos directamente en su cwd.
    cli_agent_diet_active = (
        "dev_console" in active_groups
        and not gmail_diet_active
        and _matches_any(user_norm, _CLI_AGENT_DIET_SIGNALS)
    )
    if cli_agent_diet_active:
        active_groups.discard("os_files")
        active_groups.discard("browser_media")
        active_groups.discard("local_files")
        if "web_search" in active_groups and not _matches_any(
            user_norm, _GMAIL_EXPLICIT_WEB_SIGNALS
        ):
            active_groups.discard("web_search")

    # Prioridad explícita de local_apps / local_files frente a dietas heredadas de turnos previos
    if local_apps_explicit:
        active_groups.add("local_apps")
    if local_files_explicit and not cli_agent_diet_active:
        active_groups.add("local_files")

    if has_pending_confirmation:
        active_groups.update({"gmail", "os_files", "dev_console"})

    gmail_allowed_prefixes = (
        _select_gmail_account_scope(user_norm, combined_norm, all_tools)
        if "gmail" in active_groups
        else None
    )

    selected: list[Any] = []
    present_groups: list[str] = []
    seen_groups: set[str] = set()

    for tool in all_tools:
        tool_name = _extract_tool_name(tool)
        norm_tool_name = tool_name.strip().lower()
        group = classify_tool_group(tool_name)
        if group not in active_groups:
            continue
        # En dieta Gmail, omitir get_system_info para reducir tokens innecesarios
        if gmail_diet_active and norm_tool_name == "get_system_info":
            continue
        # En dieta de Agente CLI, reducir core y dev_console a lo estrictamente esencial (<= 7 tools)
        if cli_agent_diet_active:
            if group == "core" and norm_tool_name not in _CLI_AGENT_MIN_CORE_TOOLS:
                continue
            if (
                group == "dev_console"
                and norm_tool_name not in _CLI_AGENT_ESSENTIAL_DEV_TOOLS
            ):
                continue
        # Enrutamiento por cuenta de Gmail (personal / easymoney / ambas)
        if (
            group == "gmail"
            and gmail_allowed_prefixes is not None
            and not any(norm_tool_name.startswith(p) for p in gmail_allowed_prefixes)
        ):
            continue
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
