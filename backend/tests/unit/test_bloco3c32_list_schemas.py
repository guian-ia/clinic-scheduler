from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from app.schemas.appointments import AppointmentListQuery


def test_appointment_list_query_rejects_inverted_or_over_366_day_range() -> None:
    with pytest.raises(ValidationError):
        AppointmentListQuery(date_from=date(2027, 6, 10), date_to=date(2027, 6, 9))

    with pytest.raises(ValidationError):
        AppointmentListQuery(date_from=date(2027, 1, 1), date_to=date(2028, 1, 3))

    ok = AppointmentListQuery(date_from=date(2027, 1, 1), date_to=date(2028, 1, 2))
    assert ok.limit == 20
    assert ok.offset == 0
