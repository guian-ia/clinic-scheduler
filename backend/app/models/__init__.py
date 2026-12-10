"""SQLAlchemy 2.0 ORM models registry."""

from app.models.clinic_structure import (
    InsurancePlan,
    Professional,
    ProfessionalService,
    Room,
    ScheduleBlock,
    Service,
    Specialty,
    WorkingHour,
)
from app.models.operations import AuditLog, NotificationOutbox
from app.models.patients import Patient, PatientConsent
from app.models.platform import Clinic, Invoice, PaymentWebhookEvent, Plan, Subscription
from app.models.scheduling import (
    Appointment,
    AppointmentStatusHistory,
    IdempotencyKey,
    Waitlist,
)
from app.models.users import RefreshToken, User

__all__ = [
    "Appointment",
    "AppointmentStatusHistory",
    "AuditLog",
    "Clinic",
    "IdempotencyKey",
    "InsurancePlan",
    "Invoice",
    "NotificationOutbox",
    "Patient",
    "PatientConsent",
    "PaymentWebhookEvent",
    "Plan",
    "Professional",
    "ProfessionalService",
    "RefreshToken",
    "Room",
    "ScheduleBlock",
    "Service",
    "Specialty",
    "Subscription",
    "User",
    "Waitlist",
    "WorkingHour",
]
