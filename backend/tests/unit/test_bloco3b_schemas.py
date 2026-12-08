from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest
from pydantic import ValidationError

from app.schemas.clinic import ClinicUpdateRequest
from app.schemas.common import validate_e164_phone
from app.schemas.professionals import (
    ScheduleBlockCreateRequest,
    WorkingHourItem,
    WorkingHoursPutRequest,
)
from app.schemas.users import UserCreateRequest


def test_validate_e164_phone() -> None:
    assert validate_e164_phone("+55 11 99999-0000") == "+5511999990000"
    with pytest.raises(ValueError):
        validate_e164_phone("11999990000")
    with pytest.raises(ValueError):
        validate_e164_phone("+000123")


def test_clinic_update_request_validators() -> None:
    valid = ClinicUpdateRequest(
        slug="clinica-vida-1",
        primary_color="#0F766E",
        timezone="America/Sao_Paulo",
        slot_step_minutes=15,
    )
    assert valid.primary_color == "#0f766e"

    with pytest.raises(ValidationError):
        ClinicUpdateRequest(primary_color="red")
    with pytest.raises(ValidationError):
        ClinicUpdateRequest(timezone="Invalid/Zone")
    with pytest.raises(ValidationError):
        ClinicUpdateRequest(slot_step_minutes=7)
    with pytest.raises(ValidationError):
        ClinicUpdateRequest(slug="-invalid-")


def test_working_hours_and_blocks_validation() -> None:
    ok = WorkingHoursPutRequest(
        items=[
            WorkingHourItem(weekday=1, start_time=time(8, 0), end_time=time(12, 0)),
            WorkingHourItem(weekday=1, start_time=time(12, 0), end_time=time(18, 0)),
        ]
    )
    assert len(ok.items) == 2

    with pytest.raises(ValidationError):
        WorkingHourItem(weekday=1, start_time=time(12, 0), end_time=time(12, 0))

    with pytest.raises(ValidationError):
        WorkingHoursPutRequest(
            items=[
                WorkingHourItem(weekday=1, start_time=time(8, 0), end_time=time(13, 0)),
                WorkingHourItem(weekday=1, start_time=time(12, 0), end_time=time(18, 0)),
            ]
        )

    now = datetime.now(UTC)
    with pytest.raises(ValidationError):
        ScheduleBlockCreateRequest(
            starts_at=now.replace(tzinfo=None),
            ends_at=(now + timedelta(hours=1)).replace(tzinfo=None),
        )
    with pytest.raises(ValidationError):
        ScheduleBlockCreateRequest(starts_at=now, ends_at=now)


def test_user_create_rejects_super_admin_and_unknown_permissions() -> None:
    with pytest.raises(ValidationError):
        UserCreateRequest(
            email="admin@clinica.dev",
            password="SenhaSuperForte#2026",
            full_name="Admin",
            role="super_admin",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        UserCreateRequest(
            email="rec@clinica.dev",
            password="SenhaSuperForte#2026",
            full_name="Recepcao",
            role="receptionist",
            permissions={"can_drop_database": True},
        )
