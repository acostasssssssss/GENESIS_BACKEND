# RFC / Spec de Implementación — Protección de Documentación (`/docs`) con HTTP Basic Auth + Keep-Alive para Despliegue en Nube (Render)

## 1. Objetivo Técnico
Preparar `GENESIS_BACKEND` para despliegues públicos en la nube (como Render) manteniendo el repositorio limpio y reutilizable para cualquier usuario que lo clone:

1. **Protección de Swagger / OpenAPI (`/docs`, `/redoc`, `/openapi.json`):** Requerir usuario y contraseña mediante **HTTP Basic Auth** configurados vía variables de entorno (`DOCS_USERNAME`, `DOCS_PASSWORD`), sin credenciales hardcodeadas en el código.
2. **Tarea de Keep-Alive en `main.py`:** Ejecutar una tarea asíncrona en segundo plano dentro del ciclo de vida (`lifespan`) de FastAPI que haga un `GET` periódico (por defecto cada 13 minutos) al endpoint `/health` de la URL pública configurada en `KEEP_ALIVE_URL`, para reducir suspensiones por inactividad en plataformas como Render.

---

## 2. Invariantes de Arquitectura y Seguridad
1. **Clean Architecture (0 violaciones AST):** Todos los cambios deben vivir exclusivamente en la capa de infraestructura y punto de entrada (`app/infrastructure/config/settings.py`, `app/main.py` o un módulo auxiliar en `app/infrastructure/`). No tocar `app/domain/` ni `app/application/`.
2. **Cero secretos o URLs personales en el repo:** Ninguna contraseña, usuario ni URL específica de Render debe quedar hardcodeada en el código fuente. Todo debe leerse desde `Settings` / `.env` y documentarse con valores de ejemplo en `.env.example`.
3. **Comparación segura de credenciales:** Usar `secrets.compare_digest` para validar usuario y contraseña en HTTP Basic Auth y responder `401 Unauthorized` con cabecera `WWW-Authenticate: Basic` cuando falten o sean inválidos.
4. **Comportamiento seguro por defecto según `GENESIS_MODE`:**
   - Si `DOCS_USERNAME` y `DOCS_PASSWORD` están configurados (no vacíos): proteger `/docs`, `/redoc` y `/openapi.json` con HTTP Basic Auth (aplica tanto en `cloud` como en `local`, permitiendo probar la seguridad en local).
   - Si `GENESIS_MODE=cloud` y **no** se configuraron `DOCS_USERNAME` o `DOCS_PASSWORD`: deshabilitar `/docs`, `/redoc` y `/openapi.json` (responder `404`) para evitar exponer documentación abierta accidentalmente en producción.
   - Si `GENESIS_MODE=local` y no hay credenciales configuradas: mantener `/docs`, `/redoc` y `/openapi.json` accesibles normalmente para comodidad en desarrollo.
5. **Resiliencia del Keep-Alive:** La tarea de ping no debe bloquear el arranque ni tumbar el servidor si falla la red o hay timeout; debe capturar excepciones de red (dejando pasar `asyncio.CancelledError`), registrar un `WARNING` en logs y cancelarse limpiamente al apagar la aplicación.
6. **Compatibilidad hacia atrás:** Todos los tests existentes deben seguir pasando sin romperse.

---

## 3. Especificación de Cambios por Archivo

### A. `app/infrastructure/config/settings.py` y `.env.example`
1. Agregar en `Settings`:
   - `DOCS_USERNAME: str | None = None`
   - `DOCS_PASSWORD: str | None = None`
   - `KEEP_ALIVE_ENABLED: bool = False`
   - `KEEP_ALIVE_URL: str | None = None` *(URL base pública del backend, ej. `https://tu-app.onrender.com`)*
   - `KEEP_ALIVE_INTERVAL_MINUTES: int = 13` *(intervalo en minutos entre pings; mínimo efectivo `1`)*
2. Documentar estas 5 variables en `.env.example` (comentadas o con valores seguros de plantilla, sin URLs reales ni contraseñas reales).

### B. `app/main.py` (y/o módulo auxiliar en `app/infrastructure/`)
1. **Endpoint `GET /health`:**
   - Verificar si ya existe un endpoint `GET /health`. Si no existe, crearlo devolviendo `{"status": "ok"}` (sin requerir autenticación y sin llamar a ningún LLM ni BD pesada).
2. **Protección de `/docs`, `/redoc` y `/openapi.json`:**
   - Evaluar la configuración de `settings`:
     - Cuando haya credenciales válidas (`DOCS_USERNAME` y `DOCS_PASSWORD` no vacíos): inicializar `FastAPI(..., docs_url=None, redoc_url=None, openapi_url=None)` y registrar rutas manuales para:
       - `GET /docs` → `get_swagger_ui_html(openapi_url="/openapi.json", title=f"{app.title} - Docs")`
       - `GET /redoc` → `get_redoc_html(openapi_url="/openapi.json", title=f"{app.title} - ReDoc")`
       - `GET /openapi.json` → `JSONResponse(app.openapi())`
     - Proteger las tres rutas con una dependencia `verify_docs_credentials(credentials: HTTPBasicCredentials = Depends(HTTPBasic()))` usando `secrets.compare_digest` (con `include_in_schema=False` en estas rutas).
     - Cuando `GENESIS_MODE == "cloud"` y falten credenciales: inicializar `FastAPI(..., docs_url=None, redoc_url=None, openapi_url=None)` sin registrar esas rutas.
     - Cuando `GENESIS_MODE == "local"` y falten credenciales: comportamiento estándar de FastAPI.
   - Asegurar que el flujo siga funcionando si `app` se crea mediante una función factory (ej. `create_app()`) o a nivel de módulo, de forma que los tests puedan verificar los tres escenarios limpiamente.
3. **Keep-Alive en `lifespan`:**
   - Implementar una corrutina `keep_alive_loop(base_url: str, interval_minutes: int)` (puede vivir en `app/main.py` o en `app/infrastructure/runtime/keep_alive.py`):
     - Normalizar la URL objetivo: `f"{base_url.rstrip('/')}/health"`.
     - En cada iteración: esperar `max(1, interval_minutes) * 60` segundos y ejecutar `GET` con `httpx.AsyncClient(timeout=10.0)`.
     - Registrar en logs el código de estado en nivel `DEBUG` o `INFO`, y cualquier fallo de red/timeout en `WARNING` sin detener el bucle.
   - Integrar el arranque y cancelación de la tarea en el `lifespan` existente de `FastAPI` (sin romper ninguna inicialización previa como MCP, memoria o clientes):
     - Solo lanzar la tarea si `settings.KEEP_ALIVE_ENABLED` es `True` y `settings.KEEP_ALIVE_URL` está definido y no vacío.
     - En el bloque `finally` / cierre del `lifespan`, cancelar la tarea y esperar su cierre capturando `asyncio.CancelledError`.

---

## 4. Matriz de Pruebas Obligatoria (`tests/test_cloud_hardening.py`)
1. **Protección de documentación:**
   - Con `DOCS_USERNAME` y `DOCS_PASSWORD` definidos:
     - `GET /docs`, `GET /redoc` y `GET /openapi.json` sin credenciales devuelven `401` y cabecera `WWW-Authenticate: Basic`.
     - Con usuario o contraseña incorrectos devuelven `401`.
     - Con credenciales válidas devuelven `200`.
   - En `GENESIS_MODE=cloud` sin credenciales:
     - `GET /docs`, `GET /redoc` y `GET /openapi.json` devuelven `404`.
   - En `GENESIS_MODE=local` sin credenciales:
     - `GET /docs` devuelve `200`.
2. **Endpoint `/health` y Keep-Alive:**
   - `GET /health` devuelve `200` y JSON válido.
   - Con `KEEP_ALIVE_ENABLED=True` y `KEEP_ALIVE_URL="https://example.onrender.com"`, la corrutina llama a `https://example.onrender.com/health` (mockeando `httpx.AsyncClient` y `asyncio.sleep`).
   - Si el request lanza una excepción de red (`httpx.RequestError`), el bucle no revienta y continúa en la siguiente iteración.
   - Si `KEEP_ALIVE_ENABLED=False` o `KEEP_ALIVE_URL` está vacío, la tarea no se inicia.
   - Al cancelar la tarea en shutdown, termina limpiamente sin errores no controlados.

---

## 5. Definition of Done (DoD)
1. Ejecutar `python -m unittest discover -s tests -v` → **100% de tests pasando**.
2. Ejecutar el verificador AST de Clean Architecture → **0 violaciones** en `app/domain/` y `app/application/`.
3. Revisar `git diff --stat` para confirmar que no se expusieron secretos ni URLs personales.
4. Registrar el resumen en `GENESIS_ULTIMO_INFORME.md`.