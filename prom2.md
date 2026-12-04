# ROL Y CONTEXTO
Actúa como un Arquitecto Backend Senior en:
`C:\Users\carlos\Desktop\404-API-PY\GENESIS\GENESIS_BACKEND`

Ejecutaremos el **Micro-lote 9.1B: Protección Anti-Bucle en Tool Calling**.

# REGLA ESTRICTA DE ALCANCE
- Modifica **únicamente** `app/infrastructure/llm/openai_compatible_adapter.py` y `app/infrastructure/config/prompts.py`.
- No instales dependencias ni toques otros archivos.

# TAREAS A IMPLEMENTAR
1. **Cierre limpio en `openai_compatible_adapter.py`:**
   - Si el ciclo de `tool_calls` alcanza el máximo de rondas (5), en lugar de devolver el mensaje de error *"Se alcanzó el límite máximo de ejecución de herramientas..."*, realiza una última llamada al modelo **sin pasar `tools`** (o con `tool_choice="none"`) para que sintetice una respuesta natural con la información que haya obtenido hasta ese momento (o informe con naturalidad que no encontró el dato).
2. **Límite de búsquedas en `prompts.py`:**
   - Agrega una línea breve en `GENESIS_SYSTEM_PROMPT`: indica que use `web_search` **como máximo 1 o 2 veces por pregunta**; si tras 2 intentos no obtiene el dato exacto, debe responder honestamente con lo que encontró sin seguir reintentando.

# VERIFICACIÓN OBLIGATORIA
1. Verifica que `app.main:app` importa sin errores y que el chequeo AST de pureza sigue en 0 violaciones.
2. Prueba con un mock donde el modelo insiste en pedir `web_search` 5 veces y confirma que al final responde en texto natural sin mostrar el error de límite de herramientas.