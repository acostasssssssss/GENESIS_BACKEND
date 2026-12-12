# Hazlo tuyo: cómo adaptar GÉNESIS a tu día a día

GÉNESIS no nació como un producto cerrado ni como un asistente "talla única". Es una base abierta pensada para que la moldees a tu flujo de trabajo, tus herramientas y tu forma de programar o trabajar.

Una vez que el proyecto esté corriendo en tu equipo, estos son los pasos recomendados para que deje de ser una demo genérica y empiece a ser **tu** asistente:

---

## 1. Conéctale el cerebro que mejor se adapte a ti
El potencial de GÉNESIS depende directamente del modelo de IA que le conectes.

* **Para empezar sin costo:** Puedes arrancar con un modelo gratuito (como los de Groq) para probar la voz, las consultas rápidas y el flujo general.
* **Para tareas más pesadas:** Si quieres que razone mejor, encadene varias herramientas o te ayude a auditar código a fondo, cámbiale el proveedor o el modelo desde tu `.env` (Gemini, OpenAI, DeepSeek o cualquier API compatible).
* **Agentes externos:** Si usas agentes CLI en tu PC, puedes dejarlos conectados para que GÉNESIS los lance sobre tus proyectos cuando necesites trabajo pesado en código.

---

## 2. Preséntate en la Memoria (enséñale quién eres)
Un asistente sin contexto siempre responde genérico. Lo primero que vale la pena hacer al abrir el HUD es ir a la sección de **Memoria** (o decírselo directamente por voz) y contarle lo básico sobre ti:

* **Quién eres y a qué te dedicas** (ej. desarrollador, estudiante, freelance, etc.) y cómo prefieres que te responda (breve, técnico, paso a paso).
* **Tus proyectos activos:** Qué estás construyendo y qué stack usas en cada uno.
* **Tus rutas locales** *(si lo usas en modo local)*: Dónde guardas tus repositorios, tu carpeta de trabajo o tus documentos frecuentes. Así, cuando le pidas abrir una terminal, PowerShell, CMD o VS Code en un proyecto específico, sabrá exactamente dónde ir.

---

## 3. Dale acceso a tus herramientas (conecta tus MCP)
El verdadero salto de utilidad ocurre cuando GÉNESIS deja de ser solo un chat y se conecta a tu entorno mediante **MCP (Model Context Protocol)**:

* Conecta tus cuentas de **Gmail** para resumir correos importantes sin abrir el navegador.
* Conecta tu **GitHub** para consultar repositorios, issues o PRs directamente.
* ¿Usas otras herramientas? Como el soporte MCP es estándar, puedes enchufar otros servidores (Notion, bases de datos, calendario, etc.) según lo que realmente uses cada semana.

---

## 4. Toca el código y crea tus propias Skills
Todo el proyecto está bajo **licencia MIT** y estructurado con Clean Architecture precisamente para que puedas meterle mano sin miedo a romperlo todo:

* **Crea nuevas skills:** Si hay una tarea repetitiva en tu PC o en tu trabajo (abrir un conjunto de apps, consultar una API interna, lanzar un script propio), agrégala como una nueva skill y regístrala en el router.
* **Ajusta su personalidad:** Modifica el prompt del sistema para que hable con el tono, idioma o reglas que tú prefieras.
* **Hazlo crecer:** Cambia la interfaz del HUD, suma telemetría, prueba voces nuevas o elimina lo que no necesites.

---

## 5. Primeras órdenes para probar (Ejemplos reales)

Una vez encendido el backend y el HUD, puedes probar estas frases por voz o texto para ver en acción cada capacidad de GÉNESIS:

### Memoria personal y contexto
* *"Recuerda que me llamo Ana, soy desarrolladora backend y prefiero respuestas breves y técnicas."*
* *"Guarda en memoria que mi proyecto principal está en `C:\proyectos\mi-api`."*
* *"¿Qué sabes sobre mis proyectos actuales?"*

### Abrir aplicaciones y consolas visuales *(modo local)*
* *"Abre una terminal normal."*
* *"Abre PowerShell en `C:\proyectos\mi-api`."*
* *"Abre el CMD"* o *"Abre VS Code en mi carpeta de proyectos."*
* *"Abre Spotify"* / *"Abre la calculadora"* / *"Pon música lo-fi en YouTube."*

### Correos con Gmail MCP *(si conectaste una o más cuentas)*
* *"Revisa mis últimos 3 correos y dame un resumen."*
* *"Busca correos de GitHub o de facturas de esta semana."*
* *"Revisa los correos de mi cuenta secundaria"* o *"Compara los correos nuevos de ambas cuentas."*
* *"Redacta un borrador respondiendo al último correo de Juan confirmando la reunión."*

### Git local, GitHub MCP y Agente CLI *(modo local)*
* *"Muéstrame el `git status` y la rama actual de mi proyecto backend."*
* *"Lista mis repositorios y los últimos Pull Requests en GitHub."*
* *"Crea una rama `feature/prueba` desde `deployment`"* *(GÉNESIS te pedirá confirmación antes de ejecutar cambios).*
* *"Ejecuta el agente CLI en mi proyecto backend usando `prom.md`."*

### Visión de pantalla y búsqueda web
* *"Mira mi pantalla y dime qué error sale en la terminal."*
* *"¿Cómo está el clima hoy en Bogotá?"* o *"Busca las últimas novedades de FastAPI."*

---

## 6. Preguntas frecuentes rápidas (FAQ)

* **¿Necesito pagar alguna API para empezar?**
  No. Puedes arrancar 100% gratis combinando **Groq** (LLM + Whisper STT), **Edge-TTS** (voz neuronal), **DuckDuckGo** (búsqueda web) y **Neon** (PostgreSQL gratuito) o SQLite local.
* **¿Por qué algunas herramientas piden confirmación antes de ejecutarse?**
  Por seguridad. Acciones como borrar correos, eliminar archivos, ejecutar comandos destructivos, hacer `commit`/`push` o lanzar el agente CLI requieren confirmación explícita (por voz diciendo *"sí, adelante"* o cancelando con *"no, cancélalo"*).
* **¿Qué pasa si subo GÉNESIS a un servidor en la nube (Render, Railway, Vercel)?**
  Al activar `GENESIS_MODE=cloud`, todas las herramientas que interactúan con el PC local (abrir terminales, archivos locales, Git local, visión de pantalla, MCP `stdio`) se desactivan automáticamente. El asistente seguirá funcionando para chat, memoria, voz, búsqueda web e integraciones remotas.
* **¿Qué hago si me sale límite de tokens (TPM) en Groq?**
  Revisa el indicador **TPM** en la barra superior del HUD (muestra los segundos exactos para la recarga) o configura modelos de respaldo en `GROQ_FALLBACK_MODELS` dentro de `.env` (ver [GUIA_DE_USO.md](./GUIA_DE_USO.md)).

---

GÉNESIS es una base viva: pruébalo, rómpelo, mejóralo y adáptalo a tu beneficio. Si construyes algo útil encima o se te ocurre una mejora, siéntete libre de hacer un fork o abrir un Pull Request.
