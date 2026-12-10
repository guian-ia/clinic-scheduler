from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.schemas.appointments import AppointmentCreateRequest


def test_appointment_create_request_forbids_clinic_id_in_payload() -> None:
    with pytest.raises(ValidationError):
        AppointmentCreateRequest.model_validate(
            {
                "clinic_id": str(uuid.uuid4()),
                "patient_id": str(uuid.uuid4()),
                "professional_id": str(uuid.uuid4()),
                "service_id": str(uuid.uuid4()),
                "starts_at": datetime(2027, 6, 7, 12, 0, tzinfo=UTC).isoformat(),
            }
        )
