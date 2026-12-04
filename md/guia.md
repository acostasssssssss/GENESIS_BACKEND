

Lote 1.1 (este paso): Configuración base, arranque de FastAPI y endpoint /health (sin instalar nada nuevo todavía).

Lote 1.2: Conexión con Gemini, personalidad de Génesis (prompts.py) y primer endpoint de chat funcional.

Lote 1.3: Base de datos Neon PostgreSQL, Alembic y guardado de conversaciones/memoria.

Lote 2.1 (este paso): Creamos la arquitectura plug-and-play de skills y sus primeras 2 habilidades reales:

get_system_info: permite a Génesis consultar la fecha/hora real (Colombia UTC-5 y UTC) y el estado del sistema.

save_memory_fact: permite a Génesis guardar recuerdos permanentes en tu tabla memory_facts cuando le digas algo como "recuerda que..." o "anota esto sobre mi proyecto".

Lote 2.2 (siguiente): Conectamos el registro de skills con Function Calling de Gemini y el orquestador para que Génesis decida solo cuándo usar cada herramienta.

Ahora entramos a la Fase 3: Tiempo Real y Canales, dividida en dos lotes cortos:

Lote 3.1 (este paso): WebSockets en tiempo real (/ws/chat) con emisión de estados en vivo (connected, thinking, running_skill, reply, idle, error). Este es el puente que le dará vida al núcleo holográfico de tu HUD en React.

Lote 3.2 (siguiente): Webhook de Telegram + render.yaml para dejarlo listo para desplegar en Render gratuito.