from datetime import datetime, timedelta, timezone
from typing import Any

from app.domain.ports.skills import BaseSkillPort, SkillContext
from app.infrastructure.config.settings import settings

COLOMBIA_TZ = timezone(timedelta(hours=-5))


class SystemInfoSkill(BaseSkillPort):
    name = "get_system_info"
    description = (
        "Devuelve la fecha y hora actual (en zona horaria de Colombia UTC-5 y en UTC) "
        "junto con el estado, nombre, versión y entorno del núcleo GÉNESIS."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        now_utc = datetime.now(timezone.utc)
        now_colombia = now_utc.astimezone(COLOMBIA_TZ)
        return {
            "service": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "environment": settings.ENVIRONMENT,
            "utc_time": now_utc.isoformat(),
            "local_time_colombia": now_colombia.isoformat(),
            "status": "online",
        }
