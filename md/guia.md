

Lote 1.1 (este paso): Configuración base, arranque de FastAPI y endpoint /health (sin instalar nada nuevo todavía).

Lote 1.2: Conexión con Gemini, personalidad de Génesis (prompts.py) y primer endpoint de chat funcional.

Lote 1.3: Base de datos Neon PostgreSQL, Alembic y guardado de conversaciones/memoria.


# Recommended for most uses
DATABASE_URL=postgresql://neondb_owner:npg_pCrOTxsa2v9g@ep-late-art-bc2xfbos-pooler.c-16.us-east-1.aws.neon.tech/neondb?channel_binding=require&sslmode=require

# For uses requiring a connection without pgbouncer
DATABASE_URL_UNPOOLED=postgresql://neondb_owner:npg_pCrOTxsa2v9g@ep-late-art-bc2xfbos.c-16.us-east-1.aws.neon.tech/neondb?sslmode=require

# Parameters for constructing your own connection string
PGHOST=ep-late-art-bc2xfbos-pooler.c-16.us-east-1.aws.neon.tech
PGHOST_UNPOOLED=ep-late-art-bc2xfbos.c-16.us-east-1.aws.neon.tech
PGUSER=neondb_owner
PGDATABASE=neondb
PGPASSWORD=npg_pCrOTxsa2v9g

