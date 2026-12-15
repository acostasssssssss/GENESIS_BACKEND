import asyncio
import logging

import httpx

logger = logging.getLogger("GENESIS.keep_alive")


async def keep_alive_loop(base_url: str, interval_minutes: int = 13) -> None:
    """Realiza pings periódicos a /health para mitigar spin-down en despliegues nube."""
    target_url = f"{base_url.rstrip('/')}/health"
    interval_seconds = max(1, int(interval_minutes)) * 60

    while True:
        await asyncio.sleep(interval_seconds)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(target_url)
            logger.info(
                "Keep-alive ping %s -> HTTP %s",
                target_url,
                response.status_code,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Keep-alive ping falló (%s): %s", target_url, exc)
