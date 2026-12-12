# GÉNESIS — Modular AI Assistant Backend

> Backend conversacional y agente modular en tiempo real construido con **FastAPI**, **Clean Architecture verificada por AST**, **MCP multi-cuenta** (Gmail y GitHub), **memoria selectiva por relevancia** y **telemetría de cuota TPM en vivo**.

> 💡 **¿Acabas de clonar el proyecto?** Lee [`HAZLO_TUYO.md`](./HAZLO_TUYO.md) para aprender cómo darle contexto en la memoria, cambiarle el cerebro y adaptarlo a tu propio flujo de trabajo.

<p align="left">
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/FastAPI-0.165-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI 0.165" />
  <img src="https://img.shields.io/badge/Clean%20Architecture-AST%20Verified-0EA5E9?style=flat-square&logoColor=white" alt="Clean Architecture AST Verified" />
  <img src="https://img.shields.io/badge/Tests-120%20Passing-22C55E?style=flat-square" alt="Tests 120 Passing" />
  <img src="https://img.shields.io/badge/Protocol-MCP%20Ready-8B5CF6?style=flat-square" alt="MCP Ready" />
  <img src="https://img.shields.io/badge/Status-v0.1%20Active%20Development-F59E0B?style=flat-square" alt="v0.1 Active Development" />
</p>

> [!NOTE]
> **Primera versión en desarrollo activo (`v0.1`) — Diseñado principalmente para ejecución local (`Local-First`):**
> - **Proyecto en evolución:** Esta es la primera versión funcional de GÉNESIS y continúa en desarrollo activo, por lo que puede presentar fallos puntuales o ajustes en progreso.
> - **Pensado para correr en tu PC (`GENESIS_MODE=local`):** Su mayor potencial está en ejecutarse localmente, ya que así tiene acceso directo y controlado al equipo para abrir aplicaciones, gestionar archivos, ejecutar comandos de consola, Git local, visión de pantalla y servidores MCP `stdio`.
> - **Despliegue en la nube (`GENESIS_MODE=cloud` — ej. Render, Railway):** Si se despliega en un servidor remoto, las herramientas de control local del PC se desactivan automáticamente por seguridad y falta de entorno local; en ese modo solo operan las capacidades remotas (LLM, memoria en BD, voz, búsqueda web e integraciones/MCP remotos que no dependan del PC físico).
> - Consulta la guía operativa completa en **[GUIA_DE_USO.md](./GUIA_DE_USO.md)**.

---

### Demo Visual

> **Espacio reservado para demo (GIF / video corto de 1–2 min):**
> Flujo real desde el HUD 3D (`GENESIS_FRONTEND`) interactuando por voz y texto con `GENESIS_BACKEND` — consulta de correos multi-cuenta, inspección de repositorios Git/GitHub, estación de memoria persistente y monitor de cuota TPM en tiempo real.
>
> - Repositorio Frontend: [`GENESIS_FRONTEND`](../GENESIS_FRONTEND) *(React 19 + TypeScript + Three.js + Tauri v2)*

---

## 1. Propósito y Casos de Uso Reales

**GÉNESIS** resuelve la fricción de operar múltiples herramientas de desarrollo y productividad desde un único asistente conversacional por voz o texto, diseñado para ejecutarse en local (`GENESIS_MODE=local`) o en la nube (`GENESIS_MODE=cloud`):

- **Gestión multi-cuenta de Gmail:** buscar, leer, redactar, enviar y archivar correos entre múltiples cuentas aisladas (ej. personal y secundaria) con confirmación humana obligatoria para eliminaciones.
- **Automatización de GitHub y Git local:** inspeccionar repositorios, ramas, commits, PRs y workflows vía servidor oficial **GitHub MCP**, y ejecutar operaciones seguras de Git local (`status`, `diff`, `branch`, `commit`, `pull`, `push`) con candados de confirmación deterministas.
- **Memoria persistente orientada a proyectos:** recordar rutas locales, preferencias, reglas y contexto técnico entre sesiones sin saturar el prompt del LLM.
- **Control local asistido y visión de pantalla:** ejecutar comandos/agentes CLI en proyectos registrados con reportes estructurados, abrir recursos del sistema y analizar capturas de pantalla bajo demanda (`screen_vision`).

---

## 2. Aspectos Destacados de Ingeniería

### Clean Architecture estricta verificada por AST
- Las capas `app/domain/` y `app/application/` mantienen **0 imports externos** (sin `fastapi`, `sqlalchemy`, `httpx`, `pydantic`, `sqlite3` ni referencias a `app.infrastructure` o `app.presentation`).
- La pureza de dependencias se valida de forma automatizada mediante un analizador de árbol sintáctico (`ast`) en Python.

### Optimización de Tokens y Resiliencia LLM (Groq TPM)
- **`SkillRouter` dinámico con dieta estricta:** inyecta únicamente el subconjunto de herramientas relevante para cada turno según intención y cuenta de correo (`gmail_personal`, `gmail_easymoney` o ambas), reduciendo un turno típico de Gmail de **22+ tools a 8 tools activas**.
- **Compactación de salidas e historial acotado:** recorta y normaliza salidas largas de herramientas MCP (límite de `2,200` caracteres para Gmail) y limita el historial reciente enviado al LLM para evitar desbordamientos de contexto entre rondas de tools.
- **Resiliencia ante `HTTP 429` y `HTTP 400` (`tool_use_failed`):**
  - Ante errores de validación de *tool calls* (p. ej. tokens fugados en nombres de herramientas), reintenta automáticamente **1 vez** con `temperature=0.0` antes de conmutar al siguiente modelo.
  - Cadena de fallback multi-modelo configurable (`openai/gpt-oss-120b → openai/gpt-oss-20b → llama-3.1-8b-instant`) más respaldo opcional a Gemini (`FallbackLLMProvider`).
- **Telemetría TPM en tiempo real (0 peticiones extra):** captura los encabezados nativos `x-ratelimit-*` y `retry-after` de cada respuesta `200` y `429` de Groq, normaliza duraciones (`26.384s`, `500ms`, `1m26.4s`, `1h2m3s`) y propaga `rate_limit` por WebSocket `/ws/chat` y HTTP `POST /chat`.

### Motor de Memoria Selectiva por Relevancia
- **`MemoryRelevanceSelector` en Python puro (`< 2 ms`):** sin embeddings pesados ni dependencias ML (`torch`, `faiss`, `numpy`). Combina normalización sin tildes, stopwords ES/EN, afinidad por proyectos, solapamiento léxico (`key > category > content`), prioridad absoluta para recuerdos fijados (`is_pinned`) y fallback mínimo en mensajes genéricos.
- **Presupuesto estricto de contexto:** limita los recuerdos inyectados por turno mediante `MEMORY_MAX_CONTEXT_ITEMS` y `MEMORY_MAX_CONTEXT_CHARS`.
- **Auto-extracción determinista y migración segura:** `extract_explicit_memory` detecta instrucciones explícitas (*"recuerda que..."*, *"guarda en memoria que..."*, *"mi X es Y"*) sin llamadas adicionales al LLM, y el repositorio aplica migración idempotente de columnas (`is_pinned`, `updated_at`) tanto en PostgreSQL como en SQLite sin pérdida de datos.

### Integración MCP Multi-Cuenta con Seguridad
- **Aislamiento de credenciales OAuth:** múltiples alias de Gmail comparten el archivo de cliente OAuth mientras cada cuenta guarda su propio token independiente.
- **Perfil estricto (`allowlist`):** cada instancia de Gmail expone solo las **6 herramientas esenciales** (`search_emails`, `read_email`, `send_email`, `draft_email`, `modify_email`, `delete_email`), y GitHub MCP opera con perfil `strict` / `full` y modo `read_only` configurable.
- **Guards deterministas:** bloqueo de destinatarios inválidos/ficticios, confirmación obligatoria para acciones destructivas (`delete_email`, `os_delete_path`, comandos peligrosos) y almacén de confirmaciones pendientes (`PendingConfirmationStore`).

### Pipeline de Voz de Baja Latencia
- **STT:** transcripción de audio (`POST /api/voice/transcribe`, límite 10 MB) con **Groq Whisper** (`whisper-large-v3-turbo`) y normalización de MIME/extensiones.
- **TTS híbrido:** **ElevenLabs** con fallback automático a **Microsoft Edge TTS** (`FallbackTTSAdapter`) para continuidad ante cuotas agotadas.
- **Wake Word local:** detección de palabra clave por streaming WebSocket (`/ws/wake`) usando **Vosk** con degradación limpia si el modelo local no está instalado.

---

## 3. Diagrama de Arquitectura

```mermaid
flowchart LR
    HUD["Cliente HUD (Web / Tauri Desktop) + Telegram"]

    subgraph Presentation["Presentation Layer (FastAPI)"]
        REST["REST Routers (/chat, /memory, /voice, /health)"]
        WS["WebSockets (/ws/chat, /ws/wake)"]
    end

    subgraph Application["Application Layer (0 external imports)"]
        UC["ProcessChatUseCase / ManageMemoryUseCase"]
        SR["SkillRouter (Intent + Account Scope)"]
        MR["MemoryRelevanceSelector + MemoryExtractor"]
        PC["PendingConfirmationStore"]
    end

    subgraph Domain["Domain Layer (0 external imports)"]
        ENT["Entities (MemoryFact, LlmRateLimitInfo, AgentEvent)"]
        PORTS["Ports (LLMProvider, Repositories, Skills, TTS)"]
    end

    subgraph Infrastructure["Infrastructure Layer (Adapters)"]
        LLM["Groq OpenAI-Compatible / Gemini / Fallback"]
        MCP["MCP Bridge (Gmail Multi-Account, GitHub MCP)"]
        DB["SQLAlchemy Async (PostgreSQL / SQLite)"]
        VOICE["Whisper STT / ElevenLabs + Edge-TTS / Vosk"]
        TOOLS["Local Tools (Dev Console, Git Local, Screen Vision, OS)"]
    end

    HUD <--> REST
    HUD <--> WS
    REST --> UC
    WS --> UC
    UC --> SR
    UC --> MR
    UC --> PC
    UC --> PORTS
    SR --> ENT
    MR --> ENT
    LLM -.-> PORTS
    MCP -.-> PORTS
    DB -.-> PORTS
    VOICE -.-> PORTS
    TOOLS -.-> PORTS
```

---

## 4. Stack Tecnológico

| Capa | Tecnología | Rol en el sistema |
| --- | --- | --- |
| **API & Tiempo Real** | Python 3.12+, FastAPI `0.165.1`, Uvicorn `0.55.0` | Endpoints REST, OpenAPI y canales WebSocket (`/ws/chat`, `/ws/wake`) |
| **LLM & Orquestación** | `httpx` `0.29.0`, `google-genai` `3.7.0`, Pydantic Settings `2.16.4` | Cliente async Groq (OpenAI-compatible), respaldo Gemini, fallback y telemetría TPM |
| **MCP & Automatización** | `mcp` `2.3.0`, Node.js (`npx`), `mss` `10.2.0`, `Pillow` `13.0.0` | Puente MCP `stdio` (Gmail multi-cuenta, GitHub MCP), consola CLI, Git local y visión de pantalla |
| **Persistencia** | SQLAlchemy Async `2.1.9`, `asyncpg` `0.32.0`, Alembic `1.20.1` | Sesiones, historial y memoria a largo plazo con `is_pinned` en PostgreSQL (Neon) / SQLite |
| **Voz & Audio** | Groq Whisper, ElevenLabs API, `edge-tts` `7.4.2`, `vosk` `0.3.45` | STT de baja latencia, TTS híbrido con fallback y detección local de wake word |
| **Testing & Calidad** | `unittest` (stdlib), `httpx.ASGITransport`, verificación `ast` | 120 tests unitarios aislados (sin APIs reales) y chequeo estricto de capas |

---

## 5. Estructura del Proyecto

```text
GENESIS_BACKEND/
├── alembic/                            # Migraciones de esquema (Alembic)
├── app/
│   ├── domain/                         # Capa pura (0 imports externos)
│   │   ├── entities/                   # conversation, memory, events, confirmation, rate_limit
│   │   ├── ports/                      # llm, repositories, skills, tts, confirmation
│   │   └── exceptions.py
│   ├── application/                    # Casos de uso y servicios puros (0 imports externos)
│   │   ├── dto/                        # chat_dto.py
│   │   ├── services/                   # skill_router, memory_relevance, memory_extractor, pending_confirmation
│   │   └── use_cases/                  # process_chat, manage_memory, get_session_history, synthesize_speech
│   ├── infrastructure/                 # Adaptadores externos y configuración
│   │   ├── channels/                   # Cliente webhook de Telegram
│   │   ├── config/                     # settings.py, prompts.py
│   │   ├── confirmations/              # Almacén en memoria de confirmaciones
│   │   ├── llm/                        # openai_compatible_adapter, gemini_adapter, fallback_adapter
│   │   ├── mcp/                        # bridge.py, config.py, mcp_tool_skill.py
│   │   ├── persistence/sqlalchemy/     # database.py, models.py, repositories.py
│   │   ├── skills/                     # Registro de skills y utilidades core/web/memoria
│   │   ├── tools/                      # dev_console, cli_job_manager, git_local, screen_vision, os_files, browser_media
│   │   ├── tts/                        # elevenlabs_tts_adapter, edge_tts_adapter, fallback_tts_adapter
│   │   └── voice/                      # groq_whisper_service, wake_word_service
│   ├── presentation/api/               # Capa HTTP y WebSocket (FastAPI)
│   │   ├── routers/                    # chat, ws, wake_ws, memory, voice, health, telegram
│   │   ├── schemas/                    # Esquemas Pydantic de entrada/salida
│   │   └── dependencies.py             # Composición e inyección de dependencias
│   └── main.py                         # Entrypoint FastAPI, lifespan MCP/DB y CORS
├── tests/                              # 120 pruebas unitarias aisladas (unittest)
├── .env.example                        # Plantilla segura de variables de entorno
├── mcp_servers.example.json            # Plantilla multi-cuenta de servidores MCP
├── requirements.txt
├── alembic.ini
├── Dockerfile
└── render.yaml
```

---

## 6. Endpoints Principales y WebSockets

| Protocolo / Método | Ruta | Propósito |
| --- | --- | --- |
| `GET` | `/` | Estado básico del servicio y acceso a `/docs` |
| `GET` | `/health` | Estado de salud, versión y entorno activo |
| `WS` | `/ws/chat` | Canal bidireccional en tiempo real: estados, skills, confirmaciones, respuestas y eventos `rate_limit` |
| `WS` | `/ws/wake` | Detección local de palabra clave por streaming de audio PCM (Vosk) |
| `POST` | `/chat` | Procesamiento conversacional REST (incluye `tools_used` y `rate_limit` opcional) |
| `GET` | `/chat/sessions/{session_id}/history` | Historial cronológico de mensajes de una sesión |
| `GET` / `POST` | `/memory` | Listar y crear/actualizar recuerdos persistentes (soporta `is_pinned`) |
| `PATCH` | `/memory/{key}/pin` | Fijar o desfijar un recuerdo prioritario (`{"is_pinned": true\|false}`) |
| `DELETE` | `/memory/{fact_id}` | Eliminar un recuerdo por ID |
| `POST` | `/api/voice/transcribe` | Transcripción de audio (`multipart/form-data`, máx. 10 MB) con Groq Whisper |
| `GET` | `/voice/voices` | Catálogo de voces neuronales disponibles |
| `POST` | `/voice/speak` | Síntesis de texto a audio (ElevenLabs con fallback a Edge-TTS) |
| `POST` | `/telegram/webhook` | Webhook opcional para canal Telegram con validación de secreto |

---

## 7. Guía Rápida de Instalación y Ejecución (Quickstart)

### Prerrequisitos
- **Python 3.12+**
- **Node.js 18+ / `npx`** *(necesario solo si habilitas servidores MCP `stdio` en `GENESIS_MODE=local`)*
- **PostgreSQL** (ej. [Neon](https://neon.tech/) o instancia local) y una API Key de **Groq**

### Pasos

1. **Clonar el repositorio y crear el entorno virtual:**
   ```bash
   git clone <url-del-repositorio>
   cd GENESIS_BACKEND
   python -m venv venv
   ```
   Activar el entorno virtual:
   - **Windows (PowerShell):** `.\venv\Scripts\Activate.ps1`
   - **Linux / macOS:** `source venv/bin/activate`

2. **Instalar dependencias:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configurar variables de entorno:**
   ```bash
   cp .env.example .env
   ```
   *(En PowerShell: `Copy-Item .env.example .env`)*
   Completa al menos `DATABASE_URL` y `GROQ_API_KEY`. Consulta `.env.example` para opciones avanzadas (`GROQ_FALLBACK_MODELS`, `MEMORY_MAX_CONTEXT_ITEMS`, `MEMORY_MAX_CONTEXT_CHARS`, `TTS_PROVIDER`, `GITHUB_MCP_*`).

4. **Configurar servidores MCP (opcional, modo `local`):**
   ```bash
   cp mcp_servers.example.json mcp_servers.json
   ```
   Para conectar una o más cuentas de Gmail con tokens aislados:
   - Coloca el archivo OAuth descargado de Google Cloud en `secrets/gcp-oauth.keys.json` *(directorio ignorado por Git)*.
   - Autentica cada alias apuntando a un archivo de token distinto:
     ```powershell
     $env:GMAIL_OAUTH_PATH="secrets/gcp-oauth.keys.json"
     $env:GMAIL_CREDENTIALS_PATH="secrets/gmail_personal_token.json"
     npx -y @gongrzhe/server-gmail-autoauth-mcp auth
     ```
   - Activa `"enabled": true` en el alias correspondiente dentro de `mcp_servers.json`.

5. **Aplicar migraciones y levantar el servidor:**
   ```bash
   alembic upgrade head
   uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
   ```
   - Swagger UI: `http://127.0.0.1:8000/docs`
   - Health check: `http://127.0.0.1:8000/health`

> **Manual completo de configuración:** consulta [GUIA_DE_USO.md](./GUIA_DE_USO.md) para ver los modos `local`/`cloud`, perfiles de rendimiento según tu proveedor LLM (Free Tier vs. modelos pagos), configuración paso a paso de MCP (Gmail multi-cuenta y GitHub), skills, memoria y voz.

---

## 8. Calidad de Código, Tests y Verificación AST

### Suite completa de tests unitarios (120 tests)
Las pruebas se ejecutan de forma aislada sin consumir APIs externas:

```bash
python -m unittest discover -s tests -v
```
*(En Windows con venv sin activar: `.\venv\Scripts\python.exe -m unittest discover -s tests -v`)*

### Verificador AST de pureza Clean Architecture
Valida que `app/domain/` y `app/application/` tengan **0 imports externos** y no dependan de `app.infrastructure` ni `app.presentation`:

```bash
python -c "import ast, pathlib, sys; std=set(sys.stdlib_module_names); bad=[(str(p), m) for r in ('app/domain','app/application') for p in pathlib.Path(r).rglob('*.py') for n in ast.walk(ast.parse(p.read_text(encoding='utf-8'))) for m in ([a.name for a in n.names] if isinstance(n, ast.Import) else ([n.module] if isinstance(n, ast.ImportFrom) and n.level==0 and n.module else [])) if (m.split('.')[0] not in std and m.split('.')[0] != 'app') or m.startswith(('app.infrastructure','app.presentation'))]; print('AST_VIOLATIONS:', len(bad), bad); assert not bad"
```

### Seguridad y manejo de secretos
`.gitignore` excluye explícitamente `.env`, `secrets/`, `credentials/`, `mcp_servers.json`, `*.keys.json`, `client_secret*.json` y `*token*.json`. Nunca subas tokens OAuth ni claves API al control de versiones.

---

## 9. Roadmap

- **CI/CD con GitHub Actions:** ejecutar automáticamente la verificación AST y la suite `unittest` en cada Pull Request hacia `deployment` y `master`.
- **Linting y tipado estático automatizado:** integrar `ruff` y `mypy` en el flujo de CI y pre-commit.
- **Empaquetado Docker optimizado:** imagen multi-stage ligera lista para despliegue reproducible en modo `cloud`.
- **Demo pública interactiva:** despliegue cloud de solo lectura conectado a `GENESIS_FRONTEND` junto con grabación de demo en video/GIF.
