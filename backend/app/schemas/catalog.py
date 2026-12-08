from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, Field


class NamedCatalogCreateRequest(BaseModel):
    """Create payload for name+active catalog items (specialties, rooms, insurance plans)."""

    name: str = Field(min_length=2, max_length=120)
    active: bool = True


class NamedCatalogUpdateRequest(BaseModel):
    """Update payload for name+active catalog items."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    active: bool | None = None


class NamedCatalogResponse(BaseModel):
    """Response for Specialty, Room, or InsurancePlan."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    clinic_id: uuid.UUID
    name: str
    active: bool


class ServiceCreateRequest(BaseModel):
    """Create payload for clinic services (§4.5, §5)."""

    name: str = Field(min_length=2, max_length=120)
    specialty_id: uuid.UUID | None = None
    duration_minutes: int = Field(ge=5, le=480)
    buffer_minutes: int = Field(default=0, ge=0, le=120)
    price_cents: int | None = Field(default=None, ge=0)
    active: bool = True


class ServiceUpdateRequest(BaseModel):
    """Update payload for clinic services."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    specialty_id: uuid.UUID | None = None
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    buffer_minutes: int | None = Field(default=None, ge=0, le=120)
    price_cents: int | None = Field(default=None, ge=0)
    active: bool | None = None


class ServiceResponse(BaseModel):
    """Service response model."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    clinic_id: uuid.UUID
    specialty_id: uuid.UUID | None
    name: str
    duration_minutes: int
    buffer_minutes: int
    price_cents: int | None
    active: bool
