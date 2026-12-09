import {
  MOCK_CLINIC_SETTINGS,
  MOCK_PATIENTS,
  MOCK_PROFESSIONALS,
  MOCK_SERVICES,
  buildMockAppointments,
} from "@/mocks/clinicData";
import type {
  AppointmentPreview,
  AvailabilitySlot,
  ClinicSettings,
  DashboardMetrics,
  Patient,
  Professional,
  ServiceItem,
} from "@/types/clinic";

export function getApiBaseUrl(): string {
  return process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
}

export interface ClinicDataService {
  readonly isSimulated: boolean;
  getClinicSettings(): Promise<ClinicSettings>;
  getDashboardMetrics(referenceDateIso: string): Promise<DashboardMetrics>;
  listAppointments(referenceDateIso: string): Promise<AppointmentPreview[]>;
  getMockAvailabilityForDay(
    dateIso: string,
    professionalId: string,
    appointments: AppointmentPreview[],
  ): AvailabilitySlot[];
  listPatients(): Promise<Patient[]>;
  listProfessionals(): Promise<Professional[]>;
  listServices(): Promise<ServiceItem[]>;
}

const DEFAULT_TIME_GRID = [
  "08:00",
  "08:30",
  "09:00",
  "09:30",
  "10:00",
  "10:30",
  "11:00",
  "11:30",
  "13:30",
  "14:00",
  "14:30",
  "15:00",
  "15:30",
  "16:00",
  "16:30",
];

class MockClinicDataService implements ClinicDataService {
  public readonly isSimulated = true;

  public async getClinicSettings(): Promise<ClinicSettings> {
    return structuredClone(MOCK_CLINIC_SETTINGS);
  }

  public async listAppointments(referenceDateIso: string): Promise<AppointmentPreview[]> {
    return buildMockAppointments(referenceDateIso);
  }

  public async getDashboardMetrics(referenceDateIso: string): Promise<DashboardMetrics> {
    const appointments = buildMockAppointments(referenceDateIso);
    const todayItems = appointments.filter((item) => item.dateIso === referenceDateIso);
    const activeProfessionals = MOCK_PROFESSIONALS.filter((item) => item.active).length;

    return {
      todayTotal: todayItems.length,
      confirmedCount: todayItems.filter(
        (item) =>
          item.status === "confirmado" ||
          item.status === "aguardando_atendimento" ||
          item.status === "em_atendimento",
      ).length,
      pendingCount: todayItems.filter((item) => item.status === "pendente").length,
      cancelledCount: todayItems.filter(
        (item) => item.status === "cancelado" || item.status === "nao_compareceu",
      ).length,
      totalPatients: MOCK_PATIENTS.length,
      activeProfessionals,
      upcomingAppointments: todayItems.filter(
        (item) => item.status !== "cancelado" && item.status !== "concluido",
      ),
    };
  }

  public getMockAvailabilityForDay(
    dateIso: string,
    professionalId: string,
    appointments: AppointmentPreview[],
  ): AvailabilitySlot[] {
    const occupied = new Set(
      appointments
        .filter(
          (item) =>
            item.dateIso === dateIso &&
            (professionalId === "all" || item.professionalId === professionalId) &&
            item.status !== "cancelado" &&
            item.status !== "nao_compareceu",
        )
        .map((item) => item.startTime),
    );

    return DEFAULT_TIME_GRID.map((time) =>
      occupied.has(time)
        ? { time, available: false, reason: "Horário ocupado na prévia" }
        : { time, available: true },
    );
  }

  public async listPatients(): Promise<Patient[]> {
    return structuredClone(MOCK_PATIENTS);
  }

  public async listProfessionals(): Promise<Professional[]> {
    return structuredClone(MOCK_PROFESSIONALS);
  }

  public async listServices(): Promise<ServiceItem[]> {
    return structuredClone(MOCK_SERVICES);
  }
}

export const clinicDataService: ClinicDataService = new MockClinicDataService();
