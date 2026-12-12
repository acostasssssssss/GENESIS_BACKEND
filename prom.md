# RFC / Spec de Implementación — Lectura Segura de Archivos Locales (`read_local_file`) + `initial_command` en Terminales Visuales

## 1. Objetivo Técnico
Extender las capacidades locales de GÉNESIS (exclusivamente cuando `GENESIS_MODE=local`) con dos funcionalidades diseñadas bajo arquitectura híbrida (adaptables al proveedor LLM activo):

1. **`read_local_file` (`ReadLocalFileSkill`):** Permitir que GÉNESIS lea archivos de texto locales (`.md`, `.txt`, `.py`, `.json`, `.yaml`, `.ts`, etc.) para analizar documentación o código del usuario, con:
   - Bloqueo incondicional de archivos de secretos/credenciales (independiente del modelo LLM).
   - Límite de caracteres **adaptativo según el proveedor LLM activo** (conservador en `groq` para proteger TPM, amplio en `gemini`/`openai`/`deepseek`/otros), con override explícito vía `.env`.
2. **`initial_command` en `OpenApplicationSkill`:** Permitir que, al abrir una consola visual (`cmd`, `powershell`, `terminal`), se pueda ejecutar opcionalmente un comando inicial manteniendo la ventana abierta e interactiva (`/k` en `cmd`, `-NoExit -Command` en `powershell`, y delegación a shell en `wt.exe`), sujeto a validación de seguridad y bandera de configuración en `.env`.

---

## 2. Invariantes de Arquitectura y Seguridad (No Negociables)
1. **Clean Architecture (0 violaciones AST):** `app/domain/` y `app/application/` deben permanecer libres de imports de infraestructura o librerías externas.
2. **Privacidad incondicional en `read_local_file`:**
   - Prohibido leer archivos sensibles sin importar el proveedor LLM ni la configuración de `.env`.
   - Bloquear por nombre/patrón (case-insensitive) y segmentos de ruta:
     - `.env`, `.env.*` (excepto `.env.example`, que es plantilla pública segura).
     - Llaves y certificados: `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.kdbx`, `id_rsa`, `id_ed25519`, cualquier ruta dentro de `.ssh/` o `.aws/` o `.gnupg/`.
     - Credenciales comunes: `credentials.json`, `token.json`, `client_secret*.json`, `service_account*.json`, `.netrc`, `.pypirc`, `.npmrc`, `secrets.*`.
   - Rechazar archivos binarios (verificar presencia de byte nulo `\x00` en el primer bloque leído o error de decodificación UTF-8/Latin-1) y rechazar directorios o rutas inexistentes.
   - Evitar leer archivos gigantes completos en memoria: leer como máximo `max_chars + 1` caracteres (o acotar lectura en bytes antes de decodificar).
3. **Seguridad en `initial_command` (`shell=False` estricto):**
   - `app_name` mantiene su validación exacta contra `APP_WHITELIST` (entradas como `"cmd /c dir"` o `"powershell -c whoami"` en `app_name` DEBEN seguir siendo rechazadas).
   - `initial_command` solo se acepta cuando el target resuelto es `cmd`, `powershell` o `terminal` (si se pasa para otra app como `calculadora` o `spotify`, rechazar con error claro).
   - Rechazar `initial_command` si contiene caracteres de control (`\x00`, `\r`, `\n`), si `GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS` es `False`, o si coincide con patrones destructivos/ofuscados de alto riesgo (ej. `rm -rf`, `del /s`, `rmdir /s`, `format `, `diskpart`, `shutdown`, `reg delete`, `cipher /w`, `powershell -enc`, `encodedcommand`, `iex `, `invoke-expression`).
4. **Compatibilidad hacia atrás:**
   - Todos los tests existentes (130/130) deben seguir pasando sin romper firmas ni mocks. Cuando `initial_command` sea `None`, las llamadas a `subprocess.Popen` deben mantenerse exactamente iguales a la implementación actual.

---

## 3. Especificación de Cambios por Archivo

### A. `app/infrastructure/config/settings.py` y `.env.example`
1. Agregar configuración híbrida en `Settings`:
   - `GENESIS_FILE_READ_MAX_CHARS: int | None = None` *(si es `None` o `<= 0`, se calcula automáticamente según el proveedor activo)*.
   - `GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS: bool = True` *(permite habilitar/deshabilitar `initial_command` en consolas visuales desde `.env`)*.
2. Agregar un helper/propiedad en `Settings` (ej. `effective_file_read_max_chars -> int`):
   - Si `GENESIS_FILE_READ_MAX_CHARS` está definido y es `> 0`, devolver ese valor (acotado a un techo de seguridad razonable, ej. `100_000` caracteres).
   - Si está en `None` / automático:
     - Inspeccionar el proveedor LLM activo configurado en `settings` (ej. `groq` vs otros).
     - Si el proveedor activo es `groq`: retornar `4500` caracteres.
     - Para cualquier otro proveedor (`gemini`, `openai`, `deepseek`, etc.): retornar `35000` caracteres.
3. Documentar ambas variables comentadas en `.env.example` explicando el comportamiento automático (Groq vs modelos de mayor contexto).

### B. `app/infrastructure/skills/local_pc_skills.py`
1. **Nueva skill `ReadLocalFileSkill` (`name = "read_local_file"`):**
   - Parámetros JSON schema:
     - `file_path` (`string`, requerido): ruta absoluta, con `~` o relativa a un directorio válido (si el usuario pasa una ruta relativa como `HAZLO_TUYO.md`, resolverla respecto al directorio de trabajo actual del backend o verificar si existe en disco).
   - Validación:
     - Normalizar con `Path(file_path).expanduser().resolve()`.
     - Verificar que exista, sea archivo (`.is_file()`) y pase el filtro incondicional `_is_sensitive_file(path)`.
     - Rechazar archivos binarios.
   - Lectura adaptativa:
     - Leer hasta `settings.effective_file_read_max_chars` caracteres.
     - Si el archivo fue truncado, anexar un pie claro:
       `"\n\n[... Truncado a {limit} caracteres por límite adaptativo del proveedor activo ({provider}). Puedes ajustar GENESIS_FILE_READ_MAX_CHARS en .env o cambiar de proveedor para leer archivos más extensos. ...]"`
   - Retornar el contenido precedido por una cabecera breve con nombre de archivo y cantidad de caracteres leídos.
2. **Extensión de `OpenApplicationSkill` con `initial_command: str | None = None`:**
   - Añadir `initial_command` (`string`, opcional) al schema JSON de `open_application`, aclarando que solo aplica a `cmd`, `powershell` y `terminal`, y que ejecuta el comando dejando la ventana abierta e interactiva.
   - Si `initial_command` viene vacío o solo espacios, tratarlo como `None`.
   - Si `initial_command` está presente:
     - Validar `settings.GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS` (si es `False`, retornar error informativo sin lanzar proceso).
     - Validar que el target canónico sea `cmd`, `powershell` o `terminal`.
     - Validar contra `_validate_initial_command(initial_command)` (bloqueo de `\x00`/`\r`/`\n` y patrones destructivos/ofuscados).
     - Matriz de ejecución en Windows (`sys.platform == "win32"`):
       - **`cmd`**: `subprocess.Popen([executable, "/k", initial_command], shell=False, creationflags=subprocess.CREATE_NEW_CONSOLE, **({"cwd": str(resolved_dir)} if resolved_dir else {}))`
       - **`powershell`**: `subprocess.Popen([executable, "-NoExit", "-Command", initial_command], shell=False, creationflags=subprocess.CREATE_NEW_CONSOLE, **({"cwd": str(resolved_dir)} if resolved_dir else {}))`
       - **`terminal` (`wt.exe`)**:
         - Determinar shell interno (`powershell.exe` o `pwsh.exe` disponible).
         - Sin `working_directory`: `[executable, shell_bin, "-NoExit", "-Command", initial_command]`
         - Con `working_directory`: `[executable, "-d", str(resolved_dir), shell_bin, "-NoExit", "-Command", initial_command]`
         - Ejecutar con `shell=False`.
       - Si `terminal` hizo fallback a `powershell.exe` (sin `wt.exe`), aplicar la misma regla de `powershell` con `CREATE_NEW_CONSOLE`.
   - Confirmar en el mensaje de retorno qué consola se abrió, en qué directorio (si aplica) y qué comando inicial se lanzó.

### C. `app/infrastructure/skills/registry.py`
- Registrar `ReadLocalFileSkill()` dentro del bloque `if mode == "local":` junto a `OpenApplicationSkill()` (nunca en modo `cloud`).

### D. `app/application/services/skill_router.py` (Python puro, 0 imports externos)
- Incluir `"read_local_file"` en el grupo `local_apps` (o crear un grupo `local_files` con el mismo blindaje contra dietas estrictas).
- Agregar keywords de intención de lectura de archivos en `user_norm`:
  - `"lee el archivo"`, `"leer archivo"`, `"lee este archivo"`, `"leer el documento"`, `"lee el documento"`, `"que dice el archivo"`, `"qué dice el archivo"`, `"revisa el archivo"`, `"abre y lee"`, `".md"`, `".txt"`, `".py"`, `".json"`, `".yaml"`, `".yml"`, `"readme"`, `"hazlo_tuyo"`.
- Proteger la activación frente a `gmail_diet_active` y `cli_agent_diet_active` cuando `user_norm` pida explícitamente leer un archivo local.
- Mantener el aislamiento de `dev_console` cuando el turno solo pida leer un archivo o abrir una terminal visual (sin señales de ejecutar pytest/agente CLI en segundo plano).

### E. `app/infrastructure/config/prompts.py`
- Actualizar la directriz de herramientas locales (2 líneas concisas):
  - Indicar que `read_local_file` permite leer archivos de texto locales (respetando bloqueo de secretos y límite del modelo activo).
  - Indicar que `open_application` acepta `working_directory` e `initial_command` para abrir `cmd`, `powershell` o `terminal` ejecutando un comando visible y dejando la consola abierta (nota: usar `powershell` para comandos estilo Unix como `ls`, o `dir` si el usuario pide explícitamente `cmd`).

---

## 4. Matriz de Pruebas Obligatoria (`tests/`)

### En `tests/test_local_pc_skills.py`:
1. **`ReadLocalFileSkill` — Lectura válida y truncado adaptativo:**
   - Lee correctamente un archivo `.md`/`.txt` temporal.
   - Con proveedor `groq` (modo automático), trunca un archivo grande al límite conservador (`4500`) e incluye el aviso de truncado.
   - Con otro proveedor (ej. `gemini` o `openai`) o con `GENESIS_FILE_READ_MAX_CHARS` explícito, permite leer el rango ampliado correspondiente.
2. **`ReadLocalFileSkill` — Seguridad y privacidad incondicional:**
   - Rechaza `.env`, `.env.local`, `.env.production`, `id_rsa`, `clave.pem`, `secret.key`, `credentials.json`, `token.json` **incluso** cuando el proveedor es `gemini`/`openai` y `GENESIS_FILE_READ_MAX_CHARS` es alto.
   - Permite leer `.env.example`.
   - Rechaza archivos binarios (bytes con `\x00`), directorios y rutas inexistentes.
3. **`OpenApplicationSkill` — `initial_command`:**
   - `cmd` con `initial_command="dir"` y `working_directory` válido invoca `[cmd_exe, "/k", "dir"]` con `cwd` + `CREATE_NEW_CONSOLE` + `shell=False`.
   - `powershell` con `initial_command="ls"` invoca `[ps_exe, "-NoExit", "-Command", "ls"]` con `CREATE_NEW_CONSOLE` + `shell=False`.
   - `terminal` (`wt.exe`) con `initial_command="ls"` y `working_directory` válido invoca `[wt_exe, "-d", resolved_dir, shell_bin, "-NoExit", "-Command", "ls"]`.
   - Rechaza `initial_command` para apps no consola (ej. `calculadora`), rechaza patrones destructivos (`"rm -rf /"`, `"del /s /q C:\\"`, `"powershell -enc ..."`, comandos con `\n`), y respeta `GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS=False`.
   - Mantiene intactas las pruebas previas de `open_application` sin `initial_command` y el rechazo de `"cmd /c dir"` en `app_name`.
4. **Registro condicional (`test_registry_conditional_registration_by_genesis_mode`):**
   - `read_local_file` registrada en `local` y ausente en `cloud`.

### En `tests/test_skill_router_and_desktop_skills.py`:
1. Frases como `"lee el archivo HAZLO_TUYO.md"`, `"qué dice el README.md"` y `"leer el documento notas.txt"` seleccionan `read_local_file` (tanto en turno limpio como tras un turno de Gmail o Agente CLI).
2. `"abre el cmd en C:\\proyectos y ejecuta dir"` o `"abre powershell y corre ls"` selecciona `open_application` sin arrastrar `dev_console`.

---

## 5. Definition of Done (DoD)
1. Ejecutar `python -m unittest discover -s tests -v` → **100% de tests pasando**.
2. Ejecutar el verificador AST de Clean Architecture → **0 violaciones** en `app/domain/` y `app/application/`.
3. Verificar `git diff --stat` para confirmar cambios acotados al RFC.
4. Documentar el resumen técnico en `GENESIS_ULTIMO_INFORME.md` (archivos modificados, tabla de límites adaptativos, total de tests y resultado AST).