from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.appointments import router as appointments_router
from app.api.v1.audit import router as audit_router
from app.api.v1.auth import router as auth_router
from app.api.v1.availability import router as availability_router
from app.api.v1.catalog import router as catalog_router
from app.api.v1.clinic import router as clinic_router
from app.api.v1.health import router as health_router
from app.api.v1.patients import router as patients_router
from app.api.v1.professionals import router as professionals_router
from app.api.v1.public import router as public_router
from app.api.v1.users import router as users_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(clinic_router)
api_v1_router.include_router(users_router)
api_v1_router.include_router(catalog_router)
api_v1_router.include_router(professionals_router)
api_v1_router.include_router(patients_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(availability_router)
api_v1_router.include_router(appointments_router)
api_v1_router.include_router(public_router)
