from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Awaitable

from sqlalchemy import text

from app.config.settings import Settings, get_settings
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, tenant_sessionmaker


def validate_dev_environment(settings: Settings) -> None:
    """Allow reading dev message buffer strictly in development or test."""
    if settings.ENV not in ("development", "test"):
        raise RuntimeError(
            "scripts.dev_last_message só pode ser executado em ENV=development ou ENV=test."
        )


async def fetch_last_dev_message(
    *,
    clinic_slug: str,
    phone_e164: str,
    settings: Settings,
) -> str | None:
    validate_dev_environment(settings)
    if settings.REDIS_URL is None:
        raise RuntimeError("REDIS_URL não configurado.")

    clinic_id = None
    async with tenant_sessionmaker() as session:
        row = (
            await session.execute(
                text("SELECT id FROM resolve_clinic_slug(:slug)"),
                {"slug": clinic_slug},
            )
        ).first()
        if row is not None:
            clinic_id = row[0]

    if clinic_id is None:
        return None

    redis_client = create_redis_client(settings.REDIS_URL.get_secret_value())
    try:
        key = f"dev:messages:{clinic_id}"
        raw_res = redis_client.lrange(key, 0, 49)
        entries = await raw_res if isinstance(raw_res, Awaitable) else raw_res
        for raw_item in entries:
            parsed = json.loads(str(raw_item))
            if isinstance(parsed, dict) and parsed.get("phone_e164") == phone_e164:
                return json.dumps(parsed, ensure_ascii=False)
        return None
    finally:
        await redis_client.aclose()
        await dispose_engines()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Consulta a última mensagem dev gravada em Redis (somente dev/test)."
    )
    parser.add_argument("--clinic", required=True, help="Slug da clínica")
    parser.add_argument("--phone", required=True, help="Telefone E.164 (ex.: +5511999990000)")
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
        validate_dev_environment(settings)
        msg = asyncio.run(
            fetch_last_dev_message(
                clinic_slug=args.clinic,
                phone_e164=args.phone,
                settings=settings,
            )
        )
    except Exception as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1

    if msg is None:
        print("Nenhuma mensagem encontrada para os parâmetros informados.")
        return 0
    print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
