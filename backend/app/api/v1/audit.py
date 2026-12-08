from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_tenant_session, require_clinic_permission
from app.core.errors import AuthorizationError
from app.core.rbac import Action
from app.core.tenancy import AuthenticatedUser
from app.repositories.audit import AuditRepository
from app.schemas.audit import AuditLogResponse
from app.schemas.common import PaginatedResponse

router = APIRouter(prefix="/audit-logs", tags=["Auditoria"])


@router.get(
    "",
    response_model=PaginatedResponse[AuditLogResponse],
    summary="Listar logs de auditoria da clínica",
)
async def list_audit_logs(
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.AUDIT_LOGS_READ))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    entity: str | None = None,
    action: str | None = None,
    from_dt: Annotated[datetime | None, Query(alias="from")] = None,
    to_dt: Annotated[datetime | None, Query(alias="to")] = None,
) -> PaginatedResponse[AuditLogResponse]:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    items, total = await AuditRepository(session).list_logs(
        clinic_id=user.clinic_id,
        limit=limit,
        offset=offset,
        entity=entity,
        action=action,
        created_from=from_dt,
        created_to=to_dt,
    )
    return PaginatedResponse(
        items=[AuditLogResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
