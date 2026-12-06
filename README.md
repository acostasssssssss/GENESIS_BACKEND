# GÉNESIS // Backend

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white)
![Architecture](https://img.shields.io/badge/Architecture-Clean%20Architecture-0EA5E9)
![MCP](https://img.shields.io/badge/Protocol-MCP%20Ready-8B5CF6)

Motor backend conversacional, de voz y agente con herramientas de **GÉNESIS** — un asistente personal inteligente diseñado para conectarse en tiempo real con la interfaz de escritorio/web (`GENESIS_FRONTEND`) y canales externos como Telegram.

Expone una API REST y un canal WebSocket bidireccional con soporte para modelos LLM multi-proveedor, transcripción y síntesis de voz de baja latencia, memoria persistente en PostgreSQL, búsqueda web, habilidades locales controladas y herramientas externas vía **Model Context Protocol (MCP)**.

---

## 1. Capacidades Actuales

- **Motor LLM "Solo Groq" por defecto:** opera con la cadena `openai/gpt-oss-120b` → `openai/gpt-oss-20b` mediante cliente OpenAI-compatible, con manejo automático de `HTTP 429` (`retry-after <= 10s`), exclusión de modelos agotados dentro del mismo turno, caché en memoria de lecturas (TTL de 90 s) y recorte de historial a los últimos 8 mensajes para optimizar el consumo de tokens por minuto.
- **Respaldo Gemini opcional:** arquitectura multi-proveedor (`FallbackLLMProvider`) lista para habilitarse desde `.env` mediante `ENABLE_GEMINI_FALLBACK=true` y `GEMINI_API_KEY` (recomendado para cuentas con cuota o plan pago).
- **Voz de baja latencia (STT + TTS):**
  - **Transcripción (STT):** endpoint `POST /api/voice/transcribe` impulsado por **Groq Whisper** (`whisper-large-v3-turbo`) con vocabulario guía en español, normalización de MIME/extensiones y límite de 10 MB.
  - **Síntesis neuronal (TTS):** endpoints `GET /voice/voices` y `POST /voice/speak` usando **Microsoft Edge TTS** (`es-CO-SalomeNeural` por defecto).
- **Integración Gmail vía MCP (`stdio`):** lectura, búsqueda, borradores y envío de correos mediante `@gongrzhe/server-gmail-autoauth-mcp`, con identidad de cuenta propia (`GMAIL_SELF_EMAIL`), guardrail de validación de destinatarios (bloquea direcciones sin `@` o dominios ficticios como `example.com`), compactación de cuerpos largos (2,500 caracteres) y **confirmación obligatoria por voz** para acciones destructivas (`delete_email`, `batch_delete_emails`).
- **Búsqueda web y memoria persistente:**
  - Skill `web_search` con **Tavily** (y respaldo gratuito con DuckDuckGo si `TAVILY_API_KEY` está vacía).
  - Persistencia asíncrona de sesiones, historial de chat y hechos de memoria a largo plazo (`save_memory_fact` / `delete_memory_fact` y CRUD REST `/memory`) en **PostgreSQL (Neon)** con **SQLAlchemy 2 Async + Alembic**.
- **Habilidades locales y sandbox (`GENESIS_MODE=local`):** utilidades controladas de escritorio (`local_pc_skills`, `sandbox_fs_skills`, `get_system_info`) que se desactivan automáticamente en modo `cloud`.
- **Canal Telegram opcional:** webhook (`POST /telegram/webhook`) con validación de secreto y lista blanca de `chat_id`.

---

## 2. Arquitectura y Metodología

### Clean Architecture + Regla de Pureza de Dependencias

El proyecto está organizado en 4 capas estrictas siguiendo **Clean Architecture** y **Puertos y Adaptadores (Hexagonal)**:

```
presentation/  ──▶  application/  ──▶  domain/
infrastructure/ ────────────────────▶  domain/
```

- **`app/domain/`**: entidades puras (`conversation`, `memory`, `events`, `confirmation`), excepciones de dominio y puertos/interfaces (`LLMProviderPort`, `ConversationRepositoryPort`, `MemoryRepositoryPort`, `SkillRegistryPort`, `TTSProviderPort`, `ConfirmationStorePort`).
- **`app/application/`**: casos de uso (`ProcessChatUseCase`, `GetSessionHistoryUseCase`, `ManageMemoryUseCase`, `SynthesizeSpeechUseCase`) y DTOs. Orquesta caché de lectura, guardrails de destinatarios y flujo de confirmación por voz sin acoplarse a frameworks.
- **`app/infrastructure/`**: implementaciones concretas (adaptadores Groq/Gemini/Fallback, Groq Whisper, Edge TTS, puente MCP, repositorios SQLAlchemy Async, cliente Telegram, skills y configuración Pydantic).
- **`app/presentation/`**: routers FastAPI (REST + WebSocket), esquemas Pydantic e inyección de dependencias (`dependencies.py`).

> **Regla estricta de pureza:** `app/domain/` y `app/application/` mantienen **0 imports externos** (solo biblioteca estándar de Python y módulos internos permitidos), verificable automáticamente mediante análisis AST.

### Patrones y Metodología de Trabajo

- **Patrones aplicados:** Puertos y Adaptadores, Casos de Uso, Inyección de Dependencias en FastAPI, Chain of Responsibility / Fallback para LLMs y pruebas unitarias aisladas con dobles en memoria (sin consumir APIs reales).
- **Flujo de desarrollo:** trabajo incremental por fases y lotes acotados, aislando cambios en ramas `feature/*` → `deployment` → `master`, validando pureza AST y batería de tests unitarios antes de cada integración.

---

## 3. Stack Tecnológico y Herramientas

| Categoría | Tecnología | Propósito |
| --- | --- | --- |
| Lenguaje | Python 3.12 | Runtime principal del backend |
| Framework Web / API | FastAPI `0.165.1` + Uvicorn `0.55.0` | API REST, WebSocket `/ws/chat` y documentación OpenAPI |
| Configuración | Pydantic Settings `2.16.4` + `python-dotenv` | Carga y validación tipada de variables `.env` |
| Cliente HTTP Async | `httpx` `0.29.0` | Llamadas asíncronas a Groq, Groq Whisper, Tavily y Telegram |
| Proveedor LLM Respaldo | `google-genai` `3.7.0` | Adaptador opcional para Gemini (`ENABLE_GEMINI_FALLBACK=true`) |
| Síntesis de Voz (TTS) | `edge-tts` `7.4.2` | Generación de audio neuronal en español |
| Persistencia | SQLAlchemy Async `2.1.9` + `asyncpg` `0.32.0` | ORM asíncrono contra PostgreSQL (Neon o local) |
| Migraciones | Alembic `1.20.1` | Versionado y migración de esquema de base de datos |
| Herramientas Externas | `mcp` `2.3.0` + Node.js (`npx`) | Puente Model Context Protocol (`stdio`) para Gmail |
| Pruebas | `unittest` (stdlib) + `httpx.ASGITransport` | Pruebas unitarias rápidas y aisladas sin APIs externas |

---

## 4. Estructura del Proyecto

```text
GENESIS_BACKEND/
├── alembic/                         # Migraciones de base de datos (Alembic)
│   ├── versions/
│   │   └── 74ba5c638fc6_initial_tables.py
│   └── env.py
├── app/
│   ├── domain/                      # Capa pura (0 imports externos)
│   │   ├── entities/                # confirmation, conversation, events, memory
│   │   ├── ports/                   # confirmation, llm, repositories, skills, tts
│   │   └── exceptions.py
│   ├── application/                 # Casos de uso y DTOs (0 imports externos)
│   │   ├── dto/
│   │   │   └── chat_dto.py
│   │   └── use_cases/               # process_chat, manage_memory, get_session_history, synthesize_speech
│   ├── infrastructure/              # Adaptadores externos e integraciones
│   │   ├── channels/                # telegram_client.py
│   │   ├── config/                  # settings.py, prompts.py
│   │   ├── confirmations/           # in_memory_store.py
│   │   ├── llm/                     # openai_compatible_adapter, gemini_adapter, fallback_adapter
│   │   ├── mcp/                     # bridge.py, config.py, mcp_tool_skill.py
│   │   ├── persistence/sqlalchemy/  # database.py, models.py, repositories.py
│   │   ├── skills/                  # registry, web_search, memory, system_info, local_pc, sandbox_fs
│   │   ├── tts/                     # edge_tts_adapter.py
│   │   └── voice/                   # groq_whisper_service.py
│   ├── presentation/api/            # Capa HTTP y WebSocket (FastAPI)
│   │   ├── routers/                 # chat, health, memory, telegram, voice, ws
│   │   ├── schemas/                 # chat, memory, telegram, voice, ws_events
│   │   └── dependencies.py
│   └── main.py                      # Entrypoint FastAPI, lifespan MCP y CORS
├── tests/                           # Pruebas unitarias aisladas
│   ├── test_human_confirmation.py
│   ├── test_local_pc_skills.py
│   ├── test_sandbox_fs_skills.py
│   ├── test_tool_cache_and_fallback.py
│   └── test_voice_transcribe.py
├── .env.example                     # Plantilla segura de variables de entorno
├── alembic.ini
├── Dockerfile
├── mcp_servers.example.json         # Plantilla de configuración MCP
├── render.yaml
└── requirements.txt
```

---

## 5. Requisitos Previos e Instalación Paso a Paso

### Requisitos
- **Python 3.12+**
- **PostgreSQL** (recomendado: instancia gratuita en [Neon](https://neon.tech/) o PostgreSQL local)
- **Node.js 18+ / `npx`** *(opcional, necesario solo si activas el servidor MCP de Gmail en `GENESIS_MODE=local`)*
- Cuenta y API Key de **Groq** (`console.groq.com`)

### Instalación

1. **Clonar el repositorio y entrar al directorio:**
   ```bash
   git clone <url-del-repositorio>
   cd GENESIS_BACKEND
   ```

2. **Crear y activar el entorno virtual (`venv`):**

   - **Windows (PowerShell):**
     ```powershell
     python -m venv venv
     .\venv\Scripts\Activate.ps1
     ```
   - **Linux / macOS:**
     ```bash
     python3 -m venv venv
     source venv/bin/activate
     ```

3. **Instalar dependencias:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Crear tu archivo de entorno `.env`:**
   ```bash
   cp .env.example .env
   ```
   *(En PowerShell: `Copy-Item .env.example .env`)* y completa al menos `DATABASE_URL` y `GROQ_API_KEY`.

5. **Aplicar migraciones de base de datos:**
   ```bash
   alembic upgrade head
   ```

---

## 6. Configuración (`.env` y MCP)

### Variables de Entorno (`.env.example`)

| Variable | Requerida | Valor por defecto | Descripción |
| --- | --- | --- | --- |
| `APP_NAME` | No | `GENESIS` | Nombre del servicio y logger principal |
| `APP_VERSION` | No | `0.1.0` | Versión expuesta en `/health` y OpenAPI |
| `ENVIRONMENT` | No | `development` | Entorno (`development` \| `production`) |
| `GENESIS_MODE` | No | `local` | `local` habilita MCP stdio y skills de escritorio; `cloud` los desactiva |
| `DEBUG` | No | `true` | Nivel de logging (`DEBUG` si `true`, `INFO` si `false`) |
| `CORS_ORIGINS` | No | `http://localhost:5173,http://localhost:3000` | Orígenes web permitidos (los orígenes de Tauri se agregan automáticamente) |
| `DATABASE_URL` | **Sí** | `""` | URL PostgreSQL (`postgresql://user:pass@host/db?sslmode=require`) |
| `LLM_PROVIDER` | No | `groq` | Proveedor principal (`groq` \| `gemini`) |
| `GROQ_API_KEY` | **Sí** | `""` | API Key de Groq (`gsk_tu_api_key`), usada también por Groq Whisper |
| `GROQ_BASE_URL` | No | `https://api.groq.com/openai/v1` | Endpoint base OpenAI-compatible de Groq |
| `GROQ_MODEL` | No | `openai/gpt-oss-120b` | Modelo principal en Groq |
| `GROQ_FALLBACK_MODELS` | No | `openai/gpt-oss-20b` | Modelos de respaldo en Groq separados por coma |
| `GROQ_TIMEOUT_SECONDS` | No | `18.0` | Timeout HTTP por petición a Groq |
| `ENABLE_GEMINI_FALLBACK` | No | `false` | `true` + `GEMINI_API_KEY` habilita Gemini como respaldo opcional (ideal en plan pago) |
| `GEMINI_API_KEY` | No | `""` | API Key de Google AI Studio (opcional) |
| `GEMINI_MODEL` | No | `gemini-4-hydrogen` | Modelo Gemini de respaldo |
| `GEMINI_FALLBACK_MODELS` | No | `""` | Respaldos adicionales de Gemini (vacío por defecto) |
| `GEMINI_TIMEOUT_SECONDS` | No | `18.0` | Timeout HTTP para Gemini |
| `TTS_VOICE` | No | `es-CO-SalomeNeural` | Voz neuronal por defecto para Edge TTS |
| `TTS_RATE` | No | `+0%` | Ajuste de velocidad de habla |
| `TTS_PITCH` | No | `+0Hz` | Ajuste de tono de voz |
| `TAVILY_API_KEY` | No | `""` | API Key de Tavily; si se deja vacía usa DuckDuckGo gratis |
| `WEB_SEARCH_TIMEOUT_SECONDS` | No | `8.0` | Timeout para `web_search` |
| `MCP_ENABLED` | No | `true` | Habilita el puente MCP al arrancar en modo `local` |
| `MCP_CONFIG_PATH` | No | `mcp_servers.json` | Ruta al archivo local de configuración MCP |
| `MCP_TIMEOUT_SECONDS` | No | `15.0` | Timeout por herramienta MCP (30.0 s por defecto interno en `settings.py`) |
| `MCP_MAX_RESULT_CHARS` | No | `1800` | Límite de caracteres devueltos por herramientas MCP |
| `GMAIL_SELF_EMAIL` | No | `""` | Cuenta Gmail conectada (ej. `tu-correo@gmail.com`) para evitar autoenvíos al responder |
| `TELEGRAM_BOT_TOKEN` | No | `""` | Token de `@BotFather` (opcional) |
| `TELEGRAM_WEBHOOK_SECRET` | No | `""` | Secreto de verificación del header del webhook |
| `TELEGRAM_ALLOWED_CHAT_IDS` | No | `""` | Lista de `chat_id` autorizados separados por coma |

### Configuración de MCP y Gmail (`mcp_servers.json`)

1. Copia la plantilla incluida en el repositorio:
   ```bash
   cp mcp_servers.example.json mcp_servers.json
   ```
2. Coloca tus credenciales OAuth de Google Cloud dentro de una carpeta local `secrets/` (ignorada por Git), por ejemplo:
   - `secrets/gcp-oauth.keys.json`
   - `secrets/gmail-credentials.json`
3. Ajusta las rutas en `mcp_servers.json` y define `GMAIL_SELF_EMAIL=tu-correo@gmail.com` en `.env`.
4. Mantén en `confirmation_required_tools` las acciones destructivas (`["delete_email", "batch_delete_emails"]`) para exigir confirmación explícita por voz antes de borrar correos.

---

## 7. Ejecución en Local y Endpoints Principales

Levanta el servidor de desarrollo con `uvicorn`:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- **Documentación interactiva (Swagger UI):** `http://127.0.0.1:8000/docs`
- **Verificación rápida:** `http://127.0.0.1:8000/health`

### Endpoints Registrados

| Método / Protocolo | Ruta | Descripción |
| --- | --- | --- |
| `GET` | `/` | Estado básico del servicio y enlace a `/docs` |
| `GET` | `/health` | Telemetría de estado, versión y entorno |
| `POST` | `/chat` | Envío de mensaje conversacional por HTTP REST |
| `GET` | `/chat/sessions/{session_id}/history` | Historial de mensajes de una sesión |
| `WS` | `/ws/chat` | Canal bidireccional en tiempo real (estados, skills, confirmaciones y respuestas) |
| `POST` | `/api/voice/transcribe` | Transcripción de audio (`multipart/form-data`) con Groq Whisper |
| `GET` | `/voice/voices` | Catálogo de voces disponibles para TTS |
| `POST` | `/voice/speak` | Síntesis de texto a audio MP3 (Edge TTS) |
| `GET` / `POST` | `/memory` | Listar y guardar hechos de memoria a largo plazo |
| `DELETE` | `/memory/{fact_id}` | Eliminar un hecho de memoria por ID |
| `POST` | `/telegram/webhook` | Webhook opcional para integración con Telegram |

---

## 8. Pruebas y Verificación de Calidad

### Ejecutar la Suite de Tests Unitarios

Las pruebas corren con `unittest` dentro del `venv`, sin consumir APIs externas ni requerir base de datos activa:

- **Windows (PowerShell):**
  ```powershell
  .\venv\Scripts\python.exe -m unittest discover -s tests -v
  ```
- **Linux / macOS:**
  ```bash
  ./venv/bin/python -m unittest discover -s tests -v
  ```

### Verificación AST de Pureza de Dependencias

Confirma que `app/domain/` y `app/application/` mantienen **0 imports externos** ni referencias a `infrastructure` o `presentation`:

```powershell
@'
import ast, pathlib, sys

STDLIB = set(sys.stdlib_module_names)
FORBIDDEN = []
for root in ("app/domain", "app/application"):
    for py_file in pathlib.Path(root).rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in STDLIB and top != "app":
                        FORBIDDEN.append((str(py_file), alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    if top not in STDLIB and top != "app":
                        FORBIDDEN.append((str(py_file), node.module))
                    elif node.module.startswith(("app.infrastructure", "app.presentation")):
                        FORBIDDEN.append((str(py_file), node.module))

print("AST_FORBIDDEN_COUNT:", len(FORBIDDEN))
assert not FORBIDDEN, f"Imports prohibidos detectados: {FORBIDDEN}"
'@ | .\venv\Scripts\python.exe -
```

---

## 9. Seguridad y Contribución (Preparación Open Source)

### Archivos que NUNCA deben subirse al repositorio
Asegúrate de mantener en `.gitignore` y fuera del historial de Git:
- `.env` (API keys de Groq, Gemini, Tavily, Telegram y credenciales `DATABASE_URL`)
- `secrets/` (credenciales OAuth `gcp-oauth.keys.json`, tokens `gmail-credentials.json`)
- `mcp_servers.json` (usa `mcp_servers.example.json` como plantilla versionada)
- Bases de datos locales (`*.db`, `*.sqlite*`), carpetas `venv/` y cachés `__pycache__/`

### Estado del Proyecto
**GÉNESIS Backend** se encuentra en desarrollo activo y preparado para evolucionar como proyecto Open Source. Las contribuciones deben respetar la separación de capas de Clean Architecture (0 imports externos en `domain/` y `application/`) e incluir pruebas unitarias aisladas antes de abrir un Pull Request.
