# Guía Práctica de Uso y Configuración — GÉNESIS Backend

Esta guía complementa al [README.md](./README.md) y sirve como manual operativo para configurar, ajustar y aprovechar al máximo **GÉNESIS** según tus propios modelos LLM, cuotas de API, cuentas de correo, herramientas locales y canales de voz o mensajería.

---

## Tabla de Contenidos

1. [Guía de Modos de Operación (`GENESIS_MODE`)](#1-guía-de-modos-de-operación-genesis_mode)
2. [Referencia Práctica de Variables de Entorno (`.env`) y Ajuste por Modelo LLM](#2-referencia-práctica-de-variables-de-entorno-env-y-ajuste-por-modelo-llm)
   - [Perfiles de Rendimiento según tu Proveedor / Plan de LLM](#perfiles-de-rendimiento-según-tu-proveedor--plan-de-llm)
3. [Cómo Conectar y Configurar Servidores MCP (Paso a Paso)](#3-cómo-conectar-y-configurar-servidores-mcp-paso-a-paso)
   - [3.1 Gmail (Simple y Multi-Cuenta)](#31-gmail-simple-y-multi-cuenta)
   - [3.2 GitHub MCP (Oficial por `stdio`)](#32-github-mcp-oficial-por-stdio)
4. [Catálogo de Skills, Enrutamiento Dinámico (`SkillRouter`) y Seguridad](#4-catálogo-de-skills-enrutamiento-dinámico-skillrouter-y-seguridad)
5. [Memoria Persistente y Relevancia (`MemoryRelevanceSelector`)](#5-memoria-persistente-y-relevancia-memoryrelevanceselector)
6. [Voz (STT, TTS Híbrido, Wake Word Offline) y Canal Telegram](#6-voz-stt-tts-híbrido-wake-word-offline-y-canal-telegram)
7. [Solución de Problemas Frecuentes (Troubleshooting)](#7-solución-de-problemas-frecuentes-troubleshooting)

---

## 1. Guía de Modos de Operación (`GENESIS_MODE`)

GÉNESIS adapta automáticamente sus capacidades y superficie de seguridad según el valor de `GENESIS_MODE` en `.env` (definido en `app/infrastructure/config/settings.py` y aplicado en `app/infrastructure/skills/registry.py` y `app/infrastructure/mcp/config.py`). Cualquier valor distinto a `cloud` se interpreta por defecto como `local`.

| Capacidad / Módulo | `GENESIS_MODE=local` | `GENESIS_MODE=cloud` |
| --- | :---: | :---: |
| **Chat conversacional, Memoria persistente y `get_system_info`** | Activo | Activo |
| **Búsqueda web (`web_search`: Tavily o DuckDuckGo)** | Activo | Activo |
| **Voz (Groq Whisper STT + Edge-TTS / ElevenLabs TTS)** | Activo | Activo |
| **Webhook de Telegram (`/telegram/webhook`)** | Activo | Activo |
| **Servidores MCP por transporte `stdio`** (Gmail, GitHub MCP, etc.) | Activo *(si `MCP_ENABLED=true`)* | **Desactivado automáticamente** |
| **Control de archivos y sandbox (`os_*`, `*_sandbox_*`)** | Activo | **Desactivado** |
| **Navegador y apps locales (`browser_*`, `open_url`, `open_application`)** | Activo | **Desactivado** |
| **Consola Dev y Agente CLI (`dev_run_command`, `dev_run_cli_agent`, etc.)** | Activo | **Desactivado** |
| **Git local (`dev_git_inspect`, `dev_git_execute`)** | Activo | **Desactivado** |
| **Visión de pantalla (`screen_capture_and_analyze`)** | Activo | **Desactivado** |

### Cuándo usar cada modo
- **`GENESIS_MODE=local`:** ideal cuando ejecutas GÉNESIS en tu propio equipo (por ejemplo junto al HUD de escritorio en Tauri o desde terminal local). Habilita automatizaciones del sistema operativo, consola de desarrollo, Git local, capturas de pantalla y subprocesos MCP por `stdio`.
- **`GENESIS_MODE=cloud`:** obligatorio para despliegues remotos (Render, Railway, Fly.io, Docker en VPS). Desactiva todas las herramientas con acceso al sistema operativo, subprocesos `stdio` y captura de pantalla, evitando riesgos de ejecución remota y fallos por ausencia de entorno gráfico o binarios locales.

---

## 2. Referencia Práctica de Variables de Entorno (`.env`) y Ajuste por Modelo LLM

Copia `.env.example` a `.env` en la raíz del proyecto antes de iniciar. A continuación se detalla cada bloque real definido en `app/infrastructure/config/settings.py`.

### 2.1 Aplicación y Entorno
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `APP_NAME` | `GENESIS` | Nombre del servicio mostrado en OpenAPI y logs. |
| `APP_VERSION` | `0.1.0` | Versión expuesta en `/health` y `get_system_info`. |
| `ENVIRONMENT` | `development` | Entorno lógico (`development` \| `production`). |
| `GENESIS_MODE` | `local` | Modo operativo (`local` \| `cloud`). |
| `DEBUG` | `true` | Si es `true`, habilita nivel de logging `DEBUG`. |
| `CORS_ORIGINS` | `http://localhost:5173,http://localhost:3000` | Orígenes CORS permitidos separados por coma (los orígenes de Tauri se agregan automáticamente). |

### 2.2 Base de Datos (PostgreSQL / Neon)
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `DATABASE_URL` | *(vacío)* | Cadena de conexión PostgreSQL, ej. `postgresql://usuario:clave@host/db?sslmode=require`. El adaptador convierte automáticamente a driver async (`asyncpg`) y ejecuta auto-migración segura de columnas (`is_pinned`, `updated_at`) en `memory_facts` al iniciar. |

### 2.3 Motor de IA — Proveedor Principal y Respaldo
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `LLM_PROVIDER` | `groq` | Proveedor principal: `groq` (cualquier API OpenAI-compatible) o `gemini`. |
| `GROQ_API_KEY` | *(vacío)* | Clave API del proveedor OpenAI-compatible (ej. `gsk_...` de Groq, o `sk-...` si apuntas a OpenAI/OpenRouter). |
| `GROQ_BASE_URL` | `https://api.groq.com/openai/v1` | Endpoint base OpenAI-compatible. Puedes cambiarlo a OpenAI (`https://api.openai.com/v1`), OpenRouter (`https://openrouter.ai/api/v1`) u otro servidor compatible. |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Modelo principal dentro del adaptador OpenAI-compatible. |
| `GROQ_FALLBACK_MODELS` | `openai/gpt-oss-20b,llama-3.1-8b-instant` *(en `.env.example` incluye `llama-3.3-70b-versatile`)* | Cadena de modelos de respaldo separados por coma ante HTTP `429`/`404`/`5xx` o `tool_use_failed`. |
| `GROQ_TIMEOUT_SECONDS` | `18.0` | Timeout máximo por petición al proveedor OpenAI-compatible. |
| `ENABLE_GEMINI_FALLBACK` | `false` | Cuando `LLM_PROVIDER=groq`, ponerlo en `true` (junto con `GEMINI_API_KEY`) activa a Gemini como respaldo automático de último recurso. |
| `GEMINI_API_KEY` | *(vacío)* | Clave API de Google AI Studio (`AIza...`). |
| `GEMINI_MODEL` | `gemini-4-hydrogen` | Modelo principal de Gemini (puedes usar cualquier modelo vigente de tu cuenta, ej. `gemini-2.5-flash` o `gemini-2.5-pro`). |
| `GEMINI_FALLBACK_MODELS` | *(vacío)* | Lista opcional de modelos Gemini de respaldo separados por coma. |
| `GEMINI_TIMEOUT_SECONDS` | `18.0` | Timeout máximo por petición a Gemini. |

> **Nota sobre orden de fallback:** en `app/presentation/api/dependencies.py`, si `LLM_PROVIDER=gemini`, Gemini actúa como principal y Groq queda automáticamente como respaldo si `GROQ_API_KEY` está definida. Si `LLM_PROVIDER=groq`, Gemini solo entra como respaldo si `ENABLE_GEMINI_FALLBACK=true` y `GEMINI_API_KEY` está configurada.

### 2.4 Memoria Inteligente (Presupuesto de Contexto)
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `MEMORY_MAX_CONTEXT_ITEMS` | `6` | Máximo de recuerdos inyectados al prompt del sistema en cada turno. |
| `MEMORY_MAX_CONTEXT_CHARS` | `1800` | Límite máximo de caracteres dedicados al bloque de memoria por turno. |

### 2.5 Puente MCP y GitHub MCP
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `MCP_ENABLED` | `true` | Activa o desactiva la carga del puente MCP al iniciar la app. |
| `MCP_CONFIG_PATH` | `mcp_servers.json` | Ruta al archivo JSON con tus servidores MCP locales (ignorado por Git). |
| `MCP_TIMEOUT_SECONDS` | `30.0` *(en `.env.example`: `15.0`)* | Timeout por ejecución de herramienta externa MCP. |
| `MCP_MAX_RESULT_CHARS` | `1800` | Límite de caracteres que una herramienta MCP devuelve al LLM (el excedente se recorta con `... [recortado]`). |
| `GMAIL_SELF_EMAIL` | *(vacío)* | Tu correo principal conectado; ayuda a los guards a prevenir autoenvíos accidentales. |
| `GITHUB_MCP_ENABLED` | `false` | Activa el servidor MCP oficial de GitHub por `stdio` (solo en `GENESIS_MODE=local`). |
| `GITHUB_PERSONAL_ACCESS_TOKEN` | *(vacío)* | Personal Access Token de GitHub (`ghp_...` o Fine-Grained PAT). |
| `GITHUB_MCP_COMMAND` | `github-mcp-server` | Nombre en `PATH` o ruta absoluta al binario (ej. `<RUTA_HERRAMIENTAS>/github-mcp-server`). |
| `GITHUB_MCP_PROFILE` | `strict` | `strict` (whitelisting de herramientas esenciales para cuidar TPM) \| `full` (todas las tools del toolset). |
| `GITHUB_MCP_READ_ONLY` | `true` | Si es `true`, pasa `--read-only` al binario oficial de GitHub MCP. |
| `GITHUB_MCP_TOOLSETS` | `repos,pull_requests,actions,issues` | Toolsets solicitados al binario oficial. |
| `GITHUB_DEFAULT_OWNER` | *(vacío)* | Usuario u organización de GitHub por defecto para no tener que deletrearlo por voz. |
| `GITHUB_MAIN_BRANCH` | `master` | Rama principal de referencia para advertencias de seguridad. |
| `GITHUB_STAGING_BRANCH` | `deployment` | Rama de pruebas/staging de tu flujo de trabajo. |
| `GIT_STRICT_MAIN_LOCK` | `false` | `false` permite commit/push a `master`/`main` tras confirmación; `true` los bloquea por completo. |

### 2.6 Consola de Desarrollo, Agente CLI y Sandbox
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `CLI_AGENT_COMMAND` | `ag` *(en `.env.example`: `agy`)* | Binario del agente CLI externo invocado por `dev_run_cli_agent` (ej. `agy`, `gemini`, `claude`). |
| `CLI_AGENT_CONTINUE_FLAG` | `-c` | Flag para continuar una sesión previa del agente CLI. |
| `CLI_AGENT_EXTRA_ARGS` | `--output-format text --dangerously-skip-permissions` | Argumentos no-interactivos pasados al agente CLI. |
| `CLI_AGENT_TIMEOUT_SECONDS` | `780` | Timeout máximo en segundos para tareas largas del agente CLI (13 min por defecto). |
| `CONSOLE_COMMAND_TIMEOUT_SECONDS` | `60` | Timeout máximo en segundos para comandos de consola (`dev_run_command`). |
| `GENESIS_SANDBOX_DIRS` *(opcional en entorno)* | *(vacío)* | Rutas adicionales permitidas para las skills `list_sandbox_directory` y `create_sandbox_item` (separadas por `;` en Windows o `,`), además de `Desktop` y `Documents`. |

### 2.7 Visión de Pantalla (`screen_capture_and_analyze`)
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `VISION_BASE_URL` | `https://api.groq.com/openai/v1` | Endpoint multimodal OpenAI-compatible. |
| `VISION_API_KEY` | *(vacío)* | Clave API para visión. Si queda vacía, reutiliza automáticamente `GROQ_API_KEY`. |
| `VISION_MODEL` | `qwen/qwen3.8-27b` | Modelo multimodal encargado de analizar capturas JPEG. |
| `VISION_MAX_WIDTH` | `1280` | Ancho máximo en píxeles al redimensionar la captura antes de enviarla. |
| `VISION_JPEG_QUALITY` | `80` | Calidad de compresión JPEG (`1` a `95`). |
| `VISION_MAX_TOKENS` | `450` | Límite de tokens de salida del análisis visual. |
| `VISION_TIMEOUT_SECONDS` | `25` | Timeout en segundos de la petición multimodal. |

### 2.8 Voz Neuronal (TTS), Transcripción (STT) y Wake Word
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `TTS_PROVIDER` | `edge` | `edge` (Microsoft Edge TTS gratis) \| `elevenlabs` (premium vía API REST). |
| `TTS_FALLBACK_ENABLED` | `true` | Si `TTS_PROVIDER=elevenlabs` falla (HTTP `401`/`402`/`429`/`5xx` o timeout), cae automáticamente a Edge-TTS. |
| `TTS_VOICE` | `es-CO-SalomeNeural` | Voz neuronal por defecto en Edge-TTS (ej. `es-MX-DaliaNeural`, `es-ES-AlvaroNeural`). |
| `TTS_RATE` | `+0%` | Velocidad de habla en Edge-TTS (ej. `+5%`, `-5%`). |
| `TTS_PITCH` | `+0Hz` | Tono de voz en Edge-TTS (ej. `+2Hz`, `-2Hz`). |
| `ELEVENLABS_API_KEY` | *(vacío)* | Clave API de ElevenLabs. |
| `ELEVENLABS_VOICE_ID` | *(vacío)* | Voice ID copiado desde *Voices → My Voices*. |
| `ELEVENLABS_MODEL_ID` | `eleven_flash_v2_5` | Modelo de síntesis de baja latencia de ElevenLabs. |
| `ELEVENLABS_OUTPUT_FORMAT` | `mp3_44100_128` | Formato de audio devuelto (MP3 compatible con el HUD). |
| `ELEVENLABS_STABILITY` | `0.5` | Estabilidad de la voz (`0.0` a `1.0`). |
| `ELEVENLABS_SIMILARITY_BOOST` | `0.75` | Fidelidad al timbre original (`0.0` a `1.0`). |
| `ELEVENLABS_STYLE` | `0.0` | Expresividad adicional (`0.0` minimiza latencia). |
| `ELEVENLABS_TIMEOUT_SECONDS` | `15.0` | Timeout de la llamada a ElevenLabs. |
| `VOSK_MODEL_PATH` | `models/vosk-model-small-es-0.42` | Carpeta local del modelo Vosk offline para `/ws/wake`. |
| `WAKE_WORDS` | `génesis,genesis,jenesis` | Palabras clave de activación separadas por coma. |

### 2.9 Búsqueda Web y Canal Telegram
| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `TAVILY_API_KEY` | *(vacío)* | Si se configura, `web_search` usa Tavily API (con respuesta resumida); si se deja vacía, usa **DuckDuckGo HTML gratis** sin clave. |
| `WEB_SEARCH_TIMEOUT_SECONDS` | `8.0` | Timeout para búsquedas en internet. |
| `TELEGRAM_BOT_TOKEN` | *(vacío)* | Token generado por `@BotFather`. |
| `TELEGRAM_WEBHOOK_SECRET` | *(vacío)* | Secreto validado mediante el header `X-Telegram-Bot-Api-Secret-Token`. |
| `TELEGRAM_ALLOWED_CHAT_IDS` | *(vacío)* | Lista de IDs de chat autorizados separados por coma (ej. `123456789,987654321`). Si se deja vacía, acepta cualquier chat. |

---

### Perfiles de Rendimiento según tu Proveedor / Plan de LLM

Por defecto, GÉNESIS viene calibrado para sobrevivir con holgura a cuotas estrictas de capa gratuita (como **Groq Free Tier de 8,000 TPM**). Sin embargo, si cuentas con un plan de pago o un modelo con ventana de contexto amplia, puedes relajar estos límites en `.env` para obtener respuestas más completas y con mayor memoria.

#### Perfil A — Ahorro / Free Tier (ej. Groq Free Tier 8,000 TPM)

**Por qué existen los recortes por defecto:**
- Cada definición JSON de herramienta enviada al LLM consume entre 150 y 350 tokens. Si se enviaran las 25+ tools a la vez, un solo turno superaría el límite por minuto (TPM).
- Por eso GÉNESIS combina:
  1. **`MEMORY_MAX_CONTEXT_ITEMS=6` y `MEMORY_MAX_CONTEXT_CHARS=1800`:** inyecta solo los recuerdos fijados (`is_pinned`) y los más relevantes para el turno.
  2. **`MCP_MAX_RESULT_CHARS=1800`:** evita que un correo HTML gigante o un listado largo de GitHub consuma toda la cuota en una sola ronda de *tool calling*.
  3. **Perfil estricto en `SkillRouter` y MCP:** en turnos de Gmail, `SkillRouter` activa una *dieta estricta* (solo inyecta las 6 tools de la cuenta de correo correspondiente + memoria, descartando `web_search`, `dev_console` y `get_system_info`). En turnos de Agente CLI reduce el set a las 5 tools esenciales de `dev_console` + `save_memory_fact`. En GitHub MCP, `GITHUB_MCP_PROFILE=strict` limita la exposición a 8 tools de lectura.
  4. **Cadena de fallback `GROQ_FALLBACK_MODELS`:** si el modelo principal recibe `HTTP 429` (TPM/TPD agotado), GÉNESIS aplica cooldown automático al modelo saturado y conmuta sin interrumpir la conversación al siguiente modelo de la cadena.

**Configuración recomendada en `.env` (Free Tier):**
```env
LLM_PROVIDER=groq
GROQ_API_KEY=gsk_tu_clave_aqui
GROQ_BASE_URL=https://api.groq.com/openai/v1
GROQ_MODEL=openai/gpt-oss-120b
GROQ_FALLBACK_MODELS=openai/gpt-oss-20b,llama-3.3-70b-versatile,llama-3.1-8b-instant
GROQ_TIMEOUT_SECONDS=18.0
ENABLE_GEMINI_FALLBACK=false

MEMORY_MAX_CONTEXT_ITEMS=6
MEMORY_MAX_CONTEXT_CHARS=1800
MCP_MAX_RESULT_CHARS=1800
GITHUB_MCP_PROFILE=strict
GITHUB_MCP_READ_ONLY=true
```

---

#### Perfil B — Alto Rendimiento / Modelos Pagos o con Mayor Contexto (Gemini Pago, OpenAI, OpenRouter/Claude o Groq Paid)

Cuando dispones de cuotas amplias (por ejemplo **100k–1M TPM** o planes *Pay-as-you-go*), mantener los límites del perfil Free Tier hace que GÉNESIS recorte innecesariamente correos largos, salidas de GitHub y recuerdos útiles.

**Qué variables subir o relajar en `.env`:**
1. **Ampliar presupuesto de memoria:** sube `MEMORY_MAX_CONTEXT_ITEMS` a `15`–`25` y `MEMORY_MAX_CONTEXT_CHARS` a `6000`–`12000`.
2. **Ampliar salidas de herramientas MCP:** sube `MCP_MAX_RESULT_CHARS` a `8000`–`15000` para leer correos extensos, diffs y logs de GitHub Actions sin recortes prematuros.
3. **Relajar perfil de GitHub MCP (opcional):** cambia `GITHUB_MCP_PROFILE=full` si necesitas todas las herramientas de los toolsets configurados (manteniendo `GITHUB_MCP_READ_ONLY=true` si solo deseas inspección o `false` si quieres crear PRs/ramas con confirmación).
4. **Activar doble proveedor o cambiar el proveedor principal:**
   - **Opción 1 — Groq Paid + Respaldo Gemini:** activa `ENABLE_GEMINI_FALLBACK=true` con tu `GEMINI_API_KEY`.
   - **Opción 2 — Gemini como motor principal:** configura `LLM_PROVIDER=gemini` (y deja `GROQ_API_KEY` opcional como respaldo).
   - **Opción 3 — OpenAI o OpenRouter (GPT-4o / Claude) vía adaptador OpenAI-compatible:** apunta `GROQ_BASE_URL` al endpoint del proveedor, coloca su API key en `GROQ_API_KEY` y ajusta `GROQ_MODEL` y `GROQ_FALLBACK_MODELS`.

**Ejemplo 1 — Gemini como proveedor principal (plan pago / cuota alta):**
```env
LLM_PROVIDER=gemini
GEMINI_API_KEY=AIza_tu_clave_aqui
GEMINI_MODEL=gemini-2.5-flash
GEMINI_FALLBACK_MODELS=gemini-2.5-pro
GEMINI_TIMEOUT_SECONDS=30.0

# Opcional: mantener Groq como respaldo secundario
GROQ_API_KEY=gsk_tu_clave_aqui

MEMORY_MAX_CONTEXT_ITEMS=20
MEMORY_MAX_CONTEXT_CHARS=8000
MCP_MAX_RESULT_CHARS=10000
MCP_TIMEOUT_SECONDS=30.0
GITHUB_MCP_PROFILE=full
```

**Ejemplo 2 — OpenAI / OpenRouter (o Groq Dev/Paid) con respaldo Gemini:**
```env
LLM_PROVIDER=groq
# Para OpenAI: https://api.openai.com/v1 | Para OpenRouter: https://openrouter.ai/api/v1
GROQ_BASE_URL=https://api.openai.com/v1
GROQ_API_KEY=sk-tu_clave_aqui
GROQ_MODEL=gpt-4o-mini
GROQ_FALLBACK_MODELS=gpt-4o
GROQ_TIMEOUT_SECONDS=30.0

ENABLE_GEMINI_FALLBACK=true
GEMINI_API_KEY=AIza_tu_clave_aqui
GEMINI_MODEL=gemini-2.5-flash

MEMORY_MAX_CONTEXT_ITEMS=20
MEMORY_MAX_CONTEXT_CHARS=8000
MCP_MAX_RESULT_CHARS=10000
GITHUB_MCP_PROFILE=full
```

---

## 3. Cómo Conectar y Configurar Servidores MCP (Paso a Paso)

El puente MCP (`app/infrastructure/mcp/bridge.py`) conecta servidores externos por `stdio` al arrancar FastAPI (solo cuando `GENESIS_MODE=local` y `MCP_ENABLED=true`). Requiere **Node.js 18+ (`npx`)** para servidores MCP basados en npm.

### 3.1 Gmail (Simple y Multi-Cuenta)

GÉNESIS utiliza el servidor MCP `@gongrzhe/server-gmail-autoauth-mcp` y soporta múltiples cuentas de Gmail completamente aisladas.

#### Paso 1: Crear credenciales OAuth en Google Cloud Console
1. Ingresa a [Google Cloud Console](https://console.cloud.google.com/) y crea un proyecto nuevo (ej. `genesis-gmail-mcp`).
2. Ve a **APIs & Services → Library**, busca **Gmail API** y haz clic en **Enable**.
3. Configura la pantalla de consentimiento (**OAuth consent screen / Google Auth Platform**):
   - Elige tipo **External** (a menos que uses Google Workspace interno).
   - **Diferencia crítica entre modo *Testing* y *Producción*:**
     - **Modo *Testing* (Pruebas):** debes agregar manualmente cada correo de Gmail en **Test users**. **Importante:** Google revoca automáticamente los *refresh tokens* cada **7 días**, por lo que tendrás que reautenticar semanalmente.
     - **Modo *Production* (Producción / In production):** al publicar la app (para uso personal no es obligatorio pasar verificación de Google si aceptas la advertencia de *"Aplicación no verificada"* al autorizar tu propia cuenta), los *refresh tokens* **no expiran a los 7 días** y se mantienen activos de forma indefinida.
4. Ve a **Credentials → Create Credentials → OAuth client ID**:
   - Tipo de aplicación: **Desktop app** (Aplicación de escritorio).
   - Descarga el archivo JSON de credenciales y guárdalo en la carpeta `secrets/` dentro de tu repositorio (carpeta ignorada por `.gitignore`), por ejemplo:
     `<RUTA_DEL_PROYECTO>/secrets/gcp-oauth.keys.json`

#### Paso 2: Configurar `mcp_servers.json` (una o múltiples cuentas aisladas)
Copia la plantilla base:
```bash
cp mcp_servers.example.json mcp_servers.json
```
*(En Windows PowerShell: `Copy-Item mcp_servers.example.json mcp_servers.json`)*

Para aislar múltiples cuentas (ej. `gmail_personal` y `gmail_trabajo`), cada entrada en `mcp_servers.json` debe tener:
- **`GMAIL_OAUTH_PATH`:** puede **compartir** el mismo archivo `gcp-oauth.keys.json` (si ambas cuentas pertenecen al mismo proyecto de Google Cloud) o apuntar a archivos OAuth distintos si usas proyectos GCP separados.
- **`GMAIL_CREDENTIALS_PATH`:** **DEBE ser único y distinto por cada cuenta** (ej. `gmail_personal_token.json` vs `gmail_trabajo_token.json`). Aquí es donde se guarda el token OAuth específico de cada buzón.

Ejemplo de `mcp_servers.json` con dos cuentas activas:
```json
{
  "mcpServers": {
    "gmail_personal": {
      "enabled": true,
      "description": "Cuenta principal personal",
      "transport": "stdio",
      "command": "npx",
      "args": ["-y", "@gongrzhe/server-gmail-autoauth-mcp"],
      "env": {
        "GMAIL_OAUTH_PATH": "<RUTA_DEL_PROYECTO>/secrets/gcp-oauth.keys.json",
        "GMAIL_CREDENTIALS_PATH": "<RUTA_DEL_PROYECTO>/secrets/gmail_personal_token.json"
      },
      "allowed_tools": [
        "search_emails",
        "read_email",
        "send_email",
        "draft_email",
        "modify_email",
        "delete_email"
      ],
      "blocked_tools": [],
      "confirmation_required_tools": [
        "delete_email"
      ]
    },
    "gmail_trabajo": {
      "enabled": true,
      "description": "Cuenta secundaria de trabajo",
      "transport": "stdio",
      "command": "npx",
      "args": ["-y", "@gongrzhe/server-gmail-autoauth-mcp"],
      "env": {
        "GMAIL_OAUTH_PATH": "<RUTA_DEL_PROYECTO>/secrets/gcp-oauth.keys.json",
        "GMAIL_CREDENTIALS_PATH": "<RUTA_DEL_PROYECTO>/secrets/gmail_trabajo_token.json"
      },
      "allowed_tools": [
        "search_emails",
        "read_email",
        "send_email",
        "draft_email",
        "modify_email",
        "delete_email"
      ],
      "blocked_tools": [],
      "confirmation_required_tools": [
        "delete_email"
      ]
    }
  }
}
```
*(En Windows usa barras invertidas dobles `\\` o barras normales `/` en las rutas JSON).*

#### Paso 3: Autenticar cada cuenta por separado
Ejecuta el flujo de autenticación una vez por cada cuenta, cambiando `GMAIL_CREDENTIALS_PATH` antes de cada ejecución y seleccionando la cuenta de Google correspondiente en el navegador:

**En Windows (PowerShell):**
```powershell
# 1. Autenticar cuenta personal
$env:GMAIL_OAUTH_PATH="secrets/gcp-oauth.keys.json"
$env:GMAIL_CREDENTIALS_PATH="secrets/gmail_personal_token.json"
npx -y @gongrzhe/server-gmail-autoauth-mcp auth

# 2. Autenticar cuenta de trabajo
$env:GMAIL_OAUTH_PATH="secrets/gcp-oauth.keys.json"
$env:GMAIL_CREDENTIALS_PATH="secrets/gmail_trabajo_token.json"
npx -y @gongrzhe/server-gmail-autoauth-mcp auth
```

**En Linux / macOS (Bash/Zsh):**
```bash
# 1. Autenticar cuenta personal
GMAIL_OAUTH_PATH="secrets/gcp-oauth.keys.json" \
GMAIL_CREDENTIALS_PATH="secrets/gmail_personal_token.json" \
npx -y @gongrzhe/server-gmail-autoauth-mcp auth

# 2. Autenticar cuenta de trabajo
GMAIL_OAUTH_PATH="secrets/gcp-oauth.keys.json" \
GMAIL_CREDENTIALS_PATH="secrets/gmail_trabajo_token.json" \
npx -y @gongrzhe/server-gmail-autoauth-mcp auth
```

#### Paso 4: Enseñar a GÉNESIS qué cuenta es cuál con Memoria Fijada (`is_pinned`)
Para que GÉNESIS siempre sepa a qué dirección corresponde cada alias sin que tengas que repetirlo ni arriesgarte a que quede fuera por límite de relevancia, guarda un recuerdo y **fíjalo (`is_pinned: true`)**:

1. **Vía API REST** (`POST /memory` y `PATCH /memory/{key}/pin`):
   ```bash
   curl -X POST http://127.0.0.1:8000/memory \
     -H "Content-Type: application/json" \
     -d '{
       "category": "identidad",
       "key": "cuentas_gmail",
       "content": "gmail_personal es tu-correo-personal@gmail.com (cuenta principal). gmail_trabajo es tu-correo-trabajo@gmail.com (cuenta laboral).",
       "importance": 5,
       "is_pinned": true
     }'
   ```
   Si ya existía el recuerdo, puedes fijarlo o desfijarlo en cualquier momento:
   ```bash
   curl -X PATCH http://127.0.0.1:8000/memory/cuentas_gmail/pin \
     -H "Content-Type: application/json" \
     -d '{"is_pinned": true}'
   ```
2. **Vía chat/voz:** dile directamente a GÉNESIS *"Recuerda que mi correo personal es tu-correo-personal@gmail.com y mi correo de trabajo es tu-correo-trabajo@gmail.com"* y luego fíjalo desde el panel de Memoria del HUD o con `PATCH /memory/{key}/pin`.

Además, configura `GMAIL_SELF_EMAIL=tu-correo-personal@gmail.com` en `.env` para reforzar la protección contra autoenvíos accidentales.

#### Paso 5: Perfil estricto (`allowed_tools`) y Guards de Confirmación
- **Allowlist estricta (`GMAIL_STRICT_WHITELIST`):** en `app/infrastructure/mcp/config.py`, cualquier servidor cuyo nombre empiece por `gmail` aplica automáticamente la lista blanca de **6 herramientas esenciales** (`search_emails`, `read_email`, `send_email`, `draft_email`, `modify_email`, `delete_email`) incluso si omites `allowed_tools` en el JSON. Esto bloquea herramientas secundarias (gestión de filtros, etiquetas avanzadas, etc.) que solo consumirían tokens.
- **Lista negra (`blocked_tools`):** puedes bloquear herramientas específicas por nombre exacto o subcadena (por ejemplo agregar `"send_email"` o `"delete_email"` si quieres una cuenta de solo lectura).
- **Guards de confirmación (`confirmation_required_tools`):** `delete_email` y `batch_delete_emails` están protegidas de forma determinista en `ProcessChatUseCase` (`PendingConfirmationStore`). Cuando el LLM intenta ejecutar una eliminación, GÉNESIS **detiene la ejecución**, te muestra el detalle exacto y espera tu aprobación explícita (*"sí, confirma"*, *"aprobar"*) o cancelación (*"cancelar"*, *"no"*) antes de llamar a la API de Gmail.
- **Caché de lectura:** las consultas repetidas de lectura (`search_emails`, `read_email`, `list_email_labels`) con los mismos argumentos se cachean durante **90 segundos** para ahorrar llamadas y tokens.

---

### 3.2 GitHub MCP (Oficial por `stdio`)

GÉNESIS integra el binario oficial `github-mcp-server` directamente desde `.env` sin necesidad de duplicarlo en `mcp_servers.json` (se construye en `build_github_mcp_server_config`):

1. Instala el binario `github-mcp-server` (desde los releases oficiales de GitHub) y asegúrate de que esté en tu `PATH`, o coloca su ruta absoluta en `GITHUB_MCP_COMMAND`.
2. Genera un **Personal Access Token (PAT)** en GitHub con los permisos mínimos necesarios (ej. `repo`, `actions:read`, `pull_requests:read`).
3. Configura en `.env`:
   ```env
   GITHUB_MCP_ENABLED=true
   GITHUB_PERSONAL_ACCESS_TOKEN=ghp_tu_token_aqui
   GITHUB_MCP_COMMAND=github-mcp-server
   GITHUB_MCP_PROFILE=strict
   GITHUB_MCP_READ_ONLY=true
   GITHUB_MCP_TOOLSETS=repos,pull_requests,actions,issues
   GITHUB_DEFAULT_OWNER=tu-usuario-github
   ```
4. **Seguridad integrada en `GitHubMCPToolSkill`:**
   - **Bloqueo duro (`GITHUB_HARD_BLOCKED_TOOLS`):** `delete_repository` y `delete_branch` están bloqueadas siempre, sin importar el perfil.
   - **Confirmación en escritura:** si cambias `GITHUB_MCP_READ_ONLY=false`, todas las herramientas mutadoras (`create_*`, `update_*`, `merge_*`, `push_*`, `add_*`, `fork_*`) exigen confirmación previa (`confirmed=True`) y emiten advertencia extra si apuntan a `GITHUB_MAIN_BRANCH`.
   - **Compactación de hashes:** acorta automáticamente los SHA de 40 caracteres a 7 caracteres para ahorrar tokens sin romper URLs.

---

## 4. Catálogo de Skills, Enrutamiento Dinámico (`SkillRouter`) y Seguridad

Para no saturar al LLM, `app/application/services/skill_router.py` analiza el mensaje del usuario y los últimos 2 mensajes de contexto, y **solo inyecta los grupos de herramientas necesarios** para ese turno:

| Grupo en `SkillRouter` | Herramientas reales | Cuándo se activa | Modo requerido |
| --- | --- | --- | --- |
| `core` | `save_memory_fact`, `delete_memory_fact`, `get_system_info` | Siempre activo *(en dieta Gmail se omite `get_system_info`; en dieta CLI solo queda `save_memory_fact`)* | `local` y `cloud` |
| `web_search` | `web_search` (Tavily o DuckDuckGo) | Palabras de búsqueda/clima/noticias o cuando no se activa ningún grupo específico | `local` y `cloud` |
| `gmail` | `mcp_gmail_*` (6 tools por cuenta) | Menciones a correo, email, bandeja, asunto, borrador, etc. | `local` + MCP |
| `mcp_github` | `mcp_github_*` (8 tools en `strict` read-only) | Menciones a GitHub, repos, PRs, workflows, actions, issues | `local` + MCP |
| `git_local` | `dev_git_inspect` (`status`, `branches`, `diff`, `log`), `dev_git_execute` (`checkout`, `create_branch`, `commit`, `push`, `pull`) | Comandos o estado de Git en repositorios locales (desempata automáticamente frente a `mcp_github`) | `local` |
| `dev_console` | `dev_register_project`, `dev_list_projects`, `dev_run_command`, `dev_run_cli_agent`, `dev_cli_job_status`, `dev_get_last_output` | Proyectos locales, consola, tests (`pytest`, `unittest`, `npm`, `cargo`) o delegación al agente CLI (`agy`, `gemini`, etc.) | `local` |
| `os_files` | `os_create_folder`, `os_list_directory`, `os_rename_or_move`, `os_open_in_explorer`, `os_delete_path`, `list_sandbox_directory`, `create_sandbox_item` | Carpetas, archivos, escritorio, documentos, descargas, renombrar, mover, eliminar | `local` |
| `browser_media` | `browser_open_url`, `browser_play_youtube`, `open_url`, `open_application` | YouTube, música, navegador (`brave`, `chrome`, `edge`), URLs o apps autorizadas (`vscode`, `chrome`, `edge`, `terminal`, `explorador`, `calculadora`, `bloc`, `spotify`) | `local` |
| `screen_vision` | `screen_capture_and_analyze` | Captura en memoria (`mss` + `Pillow`) y análisis multimodal de tu pantalla/monitor | `local` |

### Protecciones deterministas activas
- **Confirmación obligatoria:** `os_delete_path`, eliminaciones de Gmail (`*_delete_email`), operaciones mutadoras de Git/GitHub y comandos destructivos en consola (`rm -rf`, `Remove-Item -Recurse`, `del /s`, `format`, `shutdown`, `git reset --hard`, `git push --force`, `DROP DATABASE`).
- **Rutas protegidas del sistema:** `os_files` bloquea la raíz del disco, el perfil de usuario raíz y directorios del sistema (`Windows`, `Program Files`, `ProgramData`).
- **Sandbox estricto:** `list_sandbox_directory` y `create_sandbox_item` solo operan dentro de `Desktop`, `Documents` y `GENESIS_SANDBOX_DIRS`, bloquean `.env`, `secrets`, `.git`, `.ssh`, `*.keys.json` y `credentials.json`, nunca sobrescriben archivos existentes y solo crean archivos de texto permitidos (`.txt`, `.md`, `.json`, `.csv`, `.log` hasta 10,000 caracteres).

---

## 5. Memoria Persistente y Relevancia (`MemoryRelevanceSelector`)

El motor de memoria (`app/application/services/memory_relevance.py` y `memory_extractor.py`) funciona en Python puro (`< 2 ms`) sin requerir modelos de embeddings ni bases vectoriales:

1. **Prioridad absoluta para recuerdos fijados (`is_pinned=true`):** siempre entran primero al prompt, ordenados por `importance` y fecha de actualización. Úsalos para identidad básica, mapa de cuentas de Gmail o reglas globales.
2. **Scoring determinista para recuerdos no fijados:** puntúa coincidencia léxica sin tildes ni stopwords (`key × 6.0`, `category × 3.0`, `content × 1.5`), coincidencias por subcadena y afinidad por proyectos (`proyectos`).
3. **Fallback limpio en saludos genéricos:** si escribes *"hola"* o *"¿qué hora es?"*, solo inyecta los recuerdos fijados más hasta **2** recuerdos recientes de `identidad`/`preferencias`.
4. **Auto-extracción sin costo de LLM:** `extract_explicit_memory` detecta frases como *"recuerda que..."*, *"guarda en memoria que..."*, *"no olvides que..."* o *"mi X es Y"* y persiste el hecho automáticamente.

---

## 6. Voz (STT, TTS Híbrido, Wake Word Offline) y Canal Telegram

### 6.1 Transcripción de Voz (STT — Groq Whisper)
- Endpoint: `POST /api/voice/transcribe` (`multipart/form-data`, máximo 10 MB).
- Usa **Groq Whisper (`whisper-large-v3-turbo`)** con `GROQ_API_KEY` y un prompt inicial optimizado para español y términos de correo/comandos.

### 6.2 Síntesis de Voz (TTS Híbrido: ElevenLabs + Edge-TTS)
- Endpoint: `POST /voice/speak` y catálogo `GET /voice/voices`.
- **Modo gratuito por defecto (`TTS_PROVIDER=edge`):** usa `edge-tts` con 10 voces neuronales curadas en español (Colombia, México, España, Argentina, Chile, Venezuela y neutro).
- **Modo premium con respaldo (`TTS_PROVIDER=elevenlabs` + `TTS_FALLBACK_ENABLED=true`):** limpia Markdown y emojis antes de enviar el texto a ElevenLabs (ahorrando caracteres y mejorando dicción). Si se agotan los créditos (`HTTP 402`), hay límite de tasa (`HTTP 429`) o timeout, conmuta automáticamente a Edge-TTS sin romper la experiencia de voz.

### 6.3 Wake Word Offline (`/ws/wake` con Vosk)
Para activar GÉNESIS por palabra clave sin enviar audio continuo a internet:
1. Descarga el modelo ligero en español [`vosk-model-small-es-0.42.zip`](https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip).
2. Descomprímelo en `<RUTA_DEL_PROYECTO>/models/vosk-model-small-es-0.42`.
3. Verifica en `.env`:
   ```env
   VOSK_MODEL_PATH=models/vosk-model-small-es-0.42
   WAKE_WORDS=génesis,genesis,jenesis
   ```
4. El endpoint `/ws/wake` espera audio PCM mono a **16 kHz** y aplica un cooldown anti-rebote de 2.5 segundos. Si el modelo no está presente, se degrada limpiamente con un aviso en logs sin impedir el arranque del backend.

### 6.4 Canal Telegram (Opcional)
1. Crea un bot con `@BotFather` y copia el token en `TELEGRAM_BOT_TOKEN`.
2. Define un secreto aleatorio en `TELEGRAM_WEBHOOK_SECRET` y restringe quién puede hablarle con `TELEGRAM_ALLOWED_CHAT_IDS=123456789`.
3. Registra tu webhook HTTPS público apuntando a `POST https://<tu-dominio>/telegram/webhook` pasando `secret_token` igual a `TELEGRAM_WEBHOOK_SECRET`. Cada chat mantiene su propia sesión aislada (`tg-<chat_id>`).

---

## 7. Solución de Problemas Frecuentes (Troubleshooting)

| Síntoma | Causa probable | Solución |
| --- | --- | --- |
| `HTTP 429` frecuente en Groq | Cuota TPM de capa gratuita excedida | Mantén `MEMORY_MAX_CONTEXT_CHARS=1800`, `MCP_MAX_RESULT_CHARS=1800`, `GITHUB_MCP_PROFILE=strict` y define varios modelos en `GROQ_FALLBACK_MODELS` (o activa `ENABLE_GEMINI_FALLBACK=true`). |
| Gmail deja de autenticar tras 7 días | App OAuth en modo **Testing** en Google Cloud | Cambia la pantalla de consentimiento OAuth a **Producción** o vuelve a ejecutar `npx -y @gongrzhe/server-gmail-autoauth-mcp auth` con las rutas de esa cuenta. |
| Timeout conectando MCP al arrancar en Windows | Primera descarga de paquete `npx` lenta | Ejecuta `npx -y @gongrzhe/server-gmail-autoauth-mcp --help` manualmente una vez para poblar caché npm y/o sube `MCP_TIMEOUT_SECONDS=30.0`. |
| Skills locales o MCP no aparecen registradas | `GENESIS_MODE=cloud` activo | Cambia `GENESIS_MODE=local` en `.env` y reinicia Uvicorn. |
| ElevenLabs no suena y se escucha voz de Edge-TTS | `ELEVENLABS_API_KEY` / `ELEVENLABS_VOICE_ID` vacías o cuota agotada (`402`/`429`) | Revisa los logs de `GENESIS.tts.elevenlabs`; `FallbackTTSAdapter` mantiene el audio activo usando Edge-TTS automáticamente. |
| `/ws/wake` responde no disponible | Falta la carpeta del modelo Vosk | Descarga y descomprime `vosk-model-small-es-0.42` en la ruta definida en `VOSK_MODEL_PATH`. |
