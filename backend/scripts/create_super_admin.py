"""Bootstrap script to create the initial Super Admin without default passwords."""

from __future__ import annotations

import asyncio
import getpass
import os
import sys

from pydantic import BaseModel, EmailStr, ValidationError

from app.config.settings import SettingsConfigurationError, format_settings_validation_error
from app.core.rbac import Role
from app.core.security import hash_password, validate_password_strength
from app.database.session import dispose_engines, platform_sessionmaker
from app.models import User
from app.repositories.auth import AuthRepository


class _EmailCheck(BaseModel):
    email: EmailStr


async def create_super_admin(email: str, password: str) -> None:
    """Validate inputs, reject duplicates, and insert a super_admin user."""
    try:
        validated = _EmailCheck(email=email.strip().lower())
    except ValidationError as exc:
        raise ValueError("E-mail inválido para super admin.") from exc

    validate_password_strength(password)
    normalized_email = str(validated.email)

    try:
        async with platform_sessionmaker() as session, session.begin():
            repo = AuthRepository(session)
            existing = await repo.get_user_by_email(normalized_email)
            if existing is not None:
                raise ValueError(f"Usuário já cadastrado: {normalized_email}")

            session.add(
                User(
                    clinic_id=None,
                    email=normalized_email,
                    password_hash=hash_password(password),
                    full_name="Super Admin",
                    role=Role.SUPER_ADMIN.value,
                    active=True,
                )
            )
    finally:
        await dispose_engines()


def main() -> int:
    email = os.getenv("SUPER_ADMIN_EMAIL") or input("Super Admin e-mail: ").strip()
    password = os.getenv("SUPER_ADMIN_PASSWORD") or getpass.getpass("Super Admin senha: ")
    try:
        asyncio.run(create_super_admin(email, password))
    except SettingsConfigurationError as exc:
        print(f"Erro de configuração: {exc}", file=sys.stderr)
        return 1
    except ValidationError as exc:
        print(
            f"Erro de configuração: {format_settings_validation_error(exc)}",
            file=sys.stderr,
        )
        return 1
    except ValueError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    print("Super admin criado com sucesso.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
