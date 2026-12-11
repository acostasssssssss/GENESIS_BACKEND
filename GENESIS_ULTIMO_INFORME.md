# Informe de Ejecución — Documentación Práctica (`GUIA_DE_USO.md`)

**Fecha y hora:** 2026-12-09 17:02

## Resumen de la tarea
Se inspeccionó el código real de `GENESIS_BACKEND` (configuración, puente MCP, catálogo de skills y tools locales, `SkillRouter`, `MemoryRelevanceSelector`, `memory_extractor`, adaptadores LLM, TTS híbrido, STT Groq Whisper, Wake Word Vosk y router de Telegram) y se creó el manual práctico `GUIA_DE_USO.md` en la raíz del repositorio, además de enlazarlo de forma discreta desde `README.md`.

## Archivos creados / modificados
- **Creado:** `GUIA_DE_USO.md`
  - **Sección 1 — Modos de Operación (`GENESIS_MODE`):** tabla comparativa y guía práctica entre `GENESIS_MODE=local` y `GENESIS_MODE=cloud`.
  - **Sección 2 — Variables de Entorno (`.env`) y Perfiles de Rendimiento LLM:** referencia completa agrupada de `.env.example` y `app/infrastructure/config/settings.py`, más ejemplos concretos para **Perfil Ahorro / Free Tier (Groq 8,000 TPM)** y **Perfil Alto Rendimiento / Modelos Pagos (Gemini pago, OpenAI, OpenRouter o Groq Paid)**.
  - **Sección 3 — Servidores MCP paso a paso:** configuración completa de **Gmail** (Google Cloud Console, modo *Testing* 7 días vs. *Producción*, aislamiento multi-cuenta en `mcp_servers.json` con `GMAIL_OAUTH_PATH` y `GMAIL_CREDENTIALS_PATH`, autenticación con `npx -y @gongrzhe/server-gmail-autoauth-mcp auth`, memoria fijada `is_pinned`, allowlist estricta y guards de confirmación) y **GitHub MCP** (`strict`/`full`, `read_only`, bloqueos duros y confirmación en escritura).
  - **Secciones 4–7 — Skills, Memoria, Voz/Telegram y Troubleshooting:** catálogo real de grupos de `SkillRouter`, protecciones deterministas, funcionamiento de `MemoryRelevanceSelector`, pipeline STT/TTS/Wake Word (Vosk), Telegram webhook y tabla de solución de problemas frecuentes.
- **Modificado:** `README.md`
  - Se agregó un enlace discreto hacia `./GUIA_DE_USO.md` al final de la sección de Quickstart.

## Verificaciones realizadas
- 100% basado en el código fuente real del repositorio; no se modificó código Python ni tests.
- Sin secretos, claves API reales, correos privados ni rutas absolutas con nombres de usuario personales (se utilizaron placeholders genéricos en todos los ejemplos).
