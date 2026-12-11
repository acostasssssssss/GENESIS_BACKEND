# ROL Y OBJETO DE LA TAREA
Actúa como un Staff Backend Engineer y Technical Writer especialista en asistentes de IA y documentación Open Source.
Trabajarás en el repositorio actual (`GENESIS_BACKEND`).

Tu objetivo es **crear el archivo `GUIA_DE_USO.md` en la raíz del proyecto** (`./GUIA_DE_USO.md`) para complementar el `README.md`. Mientras el `README.md` presenta qué es el proyecto y su arquitectura, `GUIA_DE_USO.md` debe servir como manual práctico para que cualquier desarrollador pueda configurar, ajustar y usar GÉNESIS al máximo según sus propios modelos, APIs y necesidades.

# INSTRUCCIÓN CRÍTICA DE EJECUCIÓN
- **DEBES CREAR Y ESCRIBIR el archivo `GUIA_DE_USO.md` directamente en disco** usando tus herramientas de escritura de archivos. NO te limites a imprimir el contenido en consola.
- **100% basado en el código real:** Antes de escribir, inspecciona:
  - `.env.example` y `app/infrastructure/config/settings.py`
  - `mcp_servers.example.json` y `app/infrastructure/mcp/`
  - `app/infrastructure/skills/` (todas las skills reales: consola, PC local, filesystem/sandbox, búsqueda web, memoria, captura/pantalla/navegador, Gemini CLI, etc.)
  - `app/application/services/skill_router.py` y `app/application/services/memory_relevance.py`
  - `app/infrastructure/tts/` y `app/infrastructure/voice/`
- **Sin secretos ni datos privados:** NO incluyas correos reales, claves API, tokens ni rutas absolutas con nombres de usuario personales (`C:\Users\carlos\...`). Usa siempre placeholders genéricos (`tu-correo@gmail.com`, `<RUTA_DEL_PROYECTO>`, `gsk_...`).
- **NO modifiques código Python ni tests.** Solo crea `GUIA_DE_USO.md` (y opcionalmente agrega un enlace discreto hacia `./GUIA_DE_USO.md` en `README.md` si ya existe).

# ESTRUCTURA OBLIGATORIA DE `GUIA_DE_USO.md`

## 1. Guía de Modos de Operación (`GENESIS_MODE`)
- Explica claramente la diferencia entre `GENESIS_MODE=local` (habilita MCP por `stdio`, skills de escritorio, consola y control del PC) y `GENESIS_MODE=cloud` (desactiva automatizaciones locales peligrosas para despliegues remotos).

## 2. Referencia Práctica de Variables de Entorno (`.env`) y Ajuste por Modelo LLM
- Agrupa y explica qué hace cada bloque de variables reales de `.env.example` / `settings.py` (LLM, memoria, MCP, voz, búsqueda web, Telegram).
- **Sección clave — Perfiles de rendimiento según tu proveedor/plan de LLM:**
  - **Perfil Ahorro / Free Tier (ej. Groq 8,000 TPM):** explica por qué vienen activos los recortes (`MEMORY_MAX_CONTEXT_ITEMS`, `MEMORY_MAX_CONTEXT_CHARS`, `MCP_MAX_RESULT_CHARS`, perfil estricto de herramientas en `SkillRouter` y cadena de fallback `GROQ_FALLBACK_MODELS`).
  - **Perfil Alto Rendimiento / Modelos Pagos o con Mayor Contexto (ej. Gemini pago, OpenAI, Claude o Groq Dev/Paid):** indica exactamente qué variables subir o relajar en `.env` (aumentar `MEMORY_MAX_CONTEXT_CHARS`, `MEMORY_MAX_CONTEXT_ITEMS`, `MCP_MAX_RESULT_CHARS`, habilitar `ENABLE_GEMINI_FALLBACK=true` o cambiar `LLM_PROVIDER` / modelo principal) para que el asistente no se autolimite cuando hay cuota holgada.

## 3. Cómo Conectar y Configurar Servidores MCP (Paso a Paso)
- **Gmail (Simple y Multi-Cuenta):**
  - Cómo habilitar Gmail API y crear credenciales OAuth en Google Cloud Console (mencionando la diferencia entre modo *Testing* donde el token expira cada 7 días y *Producción*).
  - Cómo aislar múltiples cuentas en `mcp_servers.json` (ej. `gmail_personal`, `gmail_trabajo`) compartiendo o separando `GMAIL_OAUTH_PATH` y aislando `GMAIL_CREDENTIALS_PATH`.
  - Cómo autenticar cada cuenta con `npx -y @gongrzhe/server-gmail-autoauth-mcp auth` y cómo enseñar a GÉNESIS qué cuenta es cuál usando la Memoria fijada (`is_pinned`).
  - Explicación del perfil estricto (allowlist de herramientas esenciales) y los guards de confirmación (`confirmation_required_tools`) para acciones destructivas.