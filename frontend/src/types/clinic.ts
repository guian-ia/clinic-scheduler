export type AppointmentStatus =
  | "pendente"
  | "confirmado"
  | "aguardando_atendimento"
  | "em_atendimento"
  | "concluido"
  | "cancelado"
  | "nao_compareceu";

export type DemoRole = "clinic_admin" | "receptionist" | "professional";

export type AgendaViewMode = "day" | "week" | "month";

export interface WorkingHourSlot {
  weekday: number;
  weekdayLabel: string;
  startTime: string;
  endTime: string;
}

export interface ClinicSettings {
  id: string;
  slug: string;
  name: string;
  cnpj: string;
  phone: string;
  email: string;
  address: string;
  primaryColor: string;
  timezone: string;
  minBookingNoticeMinutes: number;
  minCancelNoticeMinutes: number;
  bookingHorizonDays: number;
  slotStepMinutes: 5 | 10 | 15 | 20 | 30 | 60;
  pendingExpiryHours: number;
  dataRetentionMonths: number;
  openingHours: WorkingHourSlot[];
}

export interface Professional {
  id: string;
  displayName: string;
  specialty: string;
  councilCode: string;
  email: string;
  active: boolean;
  serviceIds: string[];
  workingHours: WorkingHourSlot[];
}

export interface ServiceItem {
  id: string;
  name: string;
  description: string;
  durationMinutes: number;
  bufferMinutes: number;
  priceCents: number;
  active: boolean;
}

export interface Patient {
  id: string;
  fullName: string;
  phoneE164: string;
  email: string;
  birthDate: string;
  insuranceName: string;
  status: "ativo" | "inativo";
  lastVisitAt: string | null;
  notes: string;
}

export interface AppointmentPreview {
  id: string;
  dateIso: string;
  startTime: string;
  endTime: string;
  patientId: string;
  patientName: string;
  professionalId: string;
  professionalName: string;
  serviceId: string;
  serviceName: string;
  roomName: string;
  status: AppointmentStatus;
  paymentType: "particular" | "convenio";
}

export interface AvailabilitySlot {
  time: string;
  available: boolean;
  reason?: string;
}

export interface DashboardMetrics {
  todayTotal: number;
  confirmedCount: number;
  pendingCount: number;
  cancelledCount: number;
  totalPatients: number;
  activeProfessionals: number;
  upcomingAppointments: AppointmentPreview[];
}
