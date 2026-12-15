# RFC / Spec de Implementación — Corrección de `SkillRouter` en `cloud`, Endurecimiento de `web_search` y System Prompt Consciente de `GENESIS_MODE`

## 1. Objetivo Técnico
Resolver los 3 fallos detectados en la auditoría de `GENESIS_MODE=cloud` para que la única diferencia operativa entre `local` y `cloud` sea el acceso al PC del usuario, manteniendo búsqueda web real y ahorro de tokens TPM:

1. **Corregir "grupos fantasma" en `SkillRouter`:** Filtrar los grupos activos contra las herramientas realmente presentes en `all_tools` antes de decidir si incluir `web_search` o aplicar dietas TPM.
2. **Endurecer `WebSearchSkill` para la nube:** Detectar bloqueos anti-bot de DuckDuckGo (`HTTP 202` / páginas de reto) con log `WARNING` explícito recomendando `TAVILY_API_KEY`.
3. **System prompt consciente de `GENESIS_MODE`:** Bifurcar `build_genesis_system_prompt()` para que en `cloud` omita instrucciones de escritorio/navegador local y declare explícitamente acceso a `web_search` y restricción de entorno remoto.

---

## 2. Invariantes de Arquitectura y Seguridad
1. **Clean Architecture (0 violaciones AST):**
   - `app/application/services/skill_router.py` debe mantenerse en Python puro sin importar nada de `app/infrastructure/`.
   - Los cambios de `web_search_skill.py`, `prompts.py` y adaptadores LLM permanecen en `app/infrastructure/`.
2. **Sin regresiones en `local`:** En `GENESIS_MODE=local`, el comportamiento del `SkillRouter` (incluyendo dietas TPM) y del system prompt debe mantenerse intacto.
3. **Sin secretos en el repositorio:** No hardcodear `TAVILY_API_KEY` ni credenciales; mantener documentación limpia en `.env.example`.

---

## 3. Especificación de Cambios por Archivo

### A. `app/application/services/skill_router.py`
1. Al inicio de `select_tools_with_groups()`:
   - Calcular `available_groups = {classify_tool_group(_extract_tool_name(t)) for t in all_tools}`.
   - Intersectar `active_groups &= available_groups` **antes** de calcular `specific_activated` y **antes** de evaluar dietas (`gmail_diet_active`, `cli_agent_diet_active`, `local_apps_explicit`, `local_files_explicit`).
2. Ampliar `_WEB_SEARCH_KEYWORDS` con términos frecuentes de consulta web en español:
   - `"web"`, `"google"`, `"pagina"`, `"sitio"`, `"link"`, `"enlace"`, `"actualidad"`, `"reciente"`, `"ultimo"`, `"ultimas"`, `"cotizacion"`, `"dolar"`, `"euro"`, `"bitcoin"`, `"partido"`, `"resultado"`, `"cuanto cuesta"`, `"quienes"`, `"donde queda"`, `"consulta en"`, `"averigua"`.
3. **Garantía en modo nube / set reducido:** Si `"web_search"` existe en `available_groups` y `len(all_tools) <= 6` (escenario típico de `GENESIS_MODE=cloud`), incluir `"web_search"` en `active_groups` por defecto para evitar falsos negativos (costo despreciable en TPM con 1 sola tool).

### B. `app/infrastructure/skills/web_search_skill.py`
1. En `_search_duckduckgo()`:
   - Verificar si `response.status_code == 202` o si el HTML contiene marcadores de reto anti-bot (`anomaly-modal`, `captcha`, `bot`) cuando `_parse_ddg_html()` devuelve `0` resultados.
   - En ese caso, registrar un log `WARNING` claro indicando posible bloqueo anti-bot de DuckDuckGo desde IP de nube y recomendando configurar `TAVILY_API_KEY`, y devolver un error estructurado claro (en lugar de `results: []` silencioso).

### C. `app/infrastructure/config/prompts.py` y Adaptadores LLM
1. Actualizar `build_genesis_system_prompt(gmail_self_email: str | None = None, genesis_mode: str | None = None)`:
   - Determinar el modo efectivo (`genesis_mode or settings.genesis_mode`).
   - Mantener un **bloque común** (`local` y `cloud`) con: memoria (`save_memory_fact`, `delete_memory_fact`), `get_system_info` y `web_search` (indicando explícitamente que **sí** cuenta con búsqueda web en vivo mediante `web_search`).
   - Mantener el **bloque exclusivo `local`** con las instrucciones actuales de archivos locales, navegador (Brave/Chrome/Edge), `open_application`, `read_local_file`, `dev_*`, `screen_capture_and_analyze`, `dev_git_*`, `mcp_github_*` y Gmail.
   - Agregar un **bloque exclusivo `cloud`** indicando de forma concisa:
     - Está corriendo en modo nube (servidor remoto) sin acceso al PC local del usuario.
     - No puede abrir navegadores, aplicaciones, archivos ni terminales locales, por lo que **nunca** debe ofrecer abrir enlaces en Brave/Chrome/Edge ni operar carpetas locales.
     - **Sí** tiene acceso a búsqueda web en vivo mediante `web_search` y a su memoria persistente.
   - En `[PROTOCOLO_BIENVENIDA]`, omitir menciones a revisar correos de Gmail o herramientas locales cuando `genesis_mode == "cloud"`.
2. En `app/infrastructure/llm/openai_compatible_adapter.py` y `app/infrastructure/llm/gemini_adapter.py`:
   - Actualizar `build_system_instruction()` para invocar `build_genesis_system_prompt(genesis_mode=settings.genesis_mode)` en lugar de usar un `GENESIS_SYSTEM_PROMPT` estático congelado al importar.

### D. `.env.example`
- Aclarar en el comentario de `TAVILY_API_KEY` que es altamente recomendada para despliegues en `GENESIS_MODE=cloud` (Render) para evitar bloqueos anti-bot de DuckDuckGo.

---

## 4. Matriz de Pruebas Obligatoria (`tests/test_cloud_hardening.py` o `tests/test_skill_router.py`)
1. **`SkillRouter` en `cloud`:**
   - Con solo las 4 tools de `cloud` (`get_system_info`, `save_memory_fact`, `delete_memory_fact`, `web_search`), verificar que `web_search` **siempre** queda seleccionada para prompts como:
     - `"averiguame los links de paginas sobre inversiones de riesgo para mi proyecto"`
     - `"revisa esta pagina web"`
     - `"que dice sobre un error en github"`
     - `"busca noticias en internet"`
2. **Detección anti-bot en `WebSearchSkill`:**
   - Mockear una respuesta `HTTP 202` (o HTML con `anomaly-modal`) en `_search_duckduckgo()` y comprobar que emite `WARNING` y no devuelve éxito silencioso con lista vacía.
3. **System prompt por modo:**
   - `build_genesis_system_prompt(genesis_mode="cloud")` **no contiene** `Brave`, `Chrome`, `Edge`, `open_application`, `read_local_file`, `dev_run_cli_agent`, `screen_capture_and_analyze`, `mcp_gmail_search_emails` ni `mcp_github_`, y **sí** menciona `web_search` y la restricción de entorno nube.
   - `build_genesis_system_prompt(genesis_mode="local")` conserva las instrucciones locales existentes.

---

## 5. Definition of Done (DoD)
1. Ejecutar `python -m unittest discover -s tests -v` → **100% de tests pasando**.
2. Ejecutar el verificador AST de Clean Architecture → **0 violaciones** en `app/domain/` y `app/application/`.
3. Revisar `git diff --stat` para confirmar que no se expusieron secretos.
4. Actualizar `GENESIS_ULTIMO_INFORME.md` con el resumen de cambios y resultados.