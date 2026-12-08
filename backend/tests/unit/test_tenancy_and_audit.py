from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import (
    get_current_user,
    require_active_clinic,
    require_permission,
    require_roles,
)
from app.core.errors import ClinicSuspendedError, register_exception_handlers
from app.core.rbac import Action, Role
from app.core.security import create_access_token
from app.core.tenancy import AuthenticatedUser, TenantContext, get_tenant_context
from app.middlewares import RequestIdMiddleware
from app.services.audit import AuditService


def test_tenant_context_from_jwt_only() -> None:
    jwt_clinic = uuid.uuid4()
    forged_clinic = uuid.uuid4()
    user_id = uuid.uuid4()
    secret = "k" * 64
    token = create_access_token(
        user_id=user_id,
        role="clinic_admin",
        clinic_id=jwt_clinic,
        secret=secret,
        now=datetime.now(UTC),
    )

    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    register_exception_handlers(app)

    @app.post("/_test/ctx")
    async def _ctx_endpoint(
        ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> dict[str, str]:
        return {"clinic_id": str(ctx.clinic_id), "user_id": str(ctx.user_id)}

    # Override settings secret cleanly
    from app.config.settings import Settings, get_settings

    app.dependency_overrides[get_settings] = lambda: Settings(
        ENV="test",
        _env_file=None,
        JWT_SECRET=secret,  # type: ignore[arg-type]
    )

    client = TestClient(app)
    resp = client.post(
        f"/_test/ctx?clinic_id={forged_clinic}",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Clinic-ID": str(forged_clinic),
        },
        json={"clinic_id": str(forged_clinic)},
    )
    assert resp.status_code == 200
    assert resp.json()["clinic_id"] == str(jwt_clinic)
    assert resp.json()["clinic_id"] != str(forged_clinic)


_ACTIVE_CLINIC_DEP = require_active_clinic()
_BILLING_CLINIC_DEP = require_active_clinic(allow_suspended=True)
_ADMIN_ONLY_DEP = require_roles(Role.CLINIC_ADMIN)
_LGPD_EXPORT_DEP = require_permission(Action.PATIENTS_LGPD_EXPORT)


def test_suspended_clinic_dependency() -> None:
    suspended_user = AuthenticatedUser(
        user_id=uuid.uuid4(),
        clinic_id=uuid.uuid4(),
        role=Role.CLINIC_ADMIN,
        email="admin@clinica.dev",
        full_name="Admin",
        permissions={},
        professional_id=None,
        clinic_status="suspensa",
    )

    app = FastAPI()
    register_exception_handlers(app)
    app.dependency_overrides[get_current_user] = lambda: suspended_user

    @app.get("/_test/normal")
    async def _normal(
        _user: Annotated[AuthenticatedUser, Depends(_ACTIVE_CLINIC_DEP)],
    ) -> dict[str, str]:
        return {"ok": "yes"}

    @app.get("/_test/billing")
    async def _billing(
        _user: Annotated[AuthenticatedUser, Depends(_BILLING_CLINIC_DEP)],
    ) -> dict[str, str]:
        return {"ok": "billing"}

    client = TestClient(app)
    r1 = client.get("/_test/normal")
    assert r1.status_code == 403
    assert r1.json()["code"] == "clinic_suspended"

    r2 = client.get("/_test/billing")
    assert r2.status_code == 200
    assert r2.json() == {"ok": "billing"}

    with pytest.raises(ClinicSuspendedError):
        raise ClinicSuspendedError("Clínica suspensa.")


def test_require_roles_and_require_permission_dependencies() -> None:
    receptionist = AuthenticatedUser(
        user_id=uuid.uuid4(),
        clinic_id=uuid.uuid4(),
        role=Role.RECEPTIONIST,
        email="rec@clinica.dev",
        full_name="Recepção",
        permissions={"can_cancel_appointments": True},
        professional_id=None,
        clinic_status="ativa",
    )
    app = FastAPI()
    register_exception_handlers(app)
    app.dependency_overrides[get_current_user] = lambda: receptionist

    @app.get("/_test/admin-only")
    async def _admin(
        _user: Annotated[AuthenticatedUser, Depends(_ADMIN_ONLY_DEP)],
    ) -> dict[str, str]:
        return {"ok": "admin"}

    @app.get("/_test/lgpd-export")
    async def _export(
        _user: Annotated[AuthenticatedUser, Depends(_LGPD_EXPORT_DEP)],
    ) -> dict[str, str]:
        return {"ok": "export"}

    client = TestClient(app)
    r_role = client.get("/_test/admin-only")
    assert r_role.status_code == 403
    assert r_role.json()["code"] == "forbidden"

    r_perm = client.get("/_test/lgpd-export")
    assert r_perm.status_code == 403
    assert r_perm.json()["code"] == "forbidden"


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)


@pytest.mark.asyncio
async def test_auth_audit_events_have_no_pii() -> None:
    session = _FakeSession()
    audit = AuditService(session)  # type: ignore[arg-type]

    await audit.record_login_failed(
        email="paciente.secreto@exemplo.dev",
        clinic_id=None,
        user_id=None,
        ip="203.0.113.10",
        request_id="req-123",
    )
    assert len(session.added) == 1
    entry = session.added[0]
    serialized = repr(getattr(entry, "after", {}))
    assert "paciente.secreto@exemplo.dev" not in serialized
    assert "email_sha256" in serialized
