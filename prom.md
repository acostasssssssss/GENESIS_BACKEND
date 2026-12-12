crear hazlo_tuyo.md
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

GÉNESIS es una base viva: pruébalo, rómpelo, mejóralo y adáptalo a tu beneficio. Si construyes algo útil encima o se te ocurre una mejora, siéntete libre de hacer un fork o abrir un Pull Request.


Un detalle útil antes del commit
Para que quien entre al repo sí vea este archivo, agrega una línea visible arriba en tu README.md (justo debajo de la introducción):

> 💡 **¿Acabas de clonar el proyecto?** Lee [`HAZLO_TUYO.md`](./HAZLO_TUYO.md) para aprender cómo darle contexto en la memoria, cambiarle el cerebro y adaptarlo a tu propio flujo de trabajo.