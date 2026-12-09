import { describe, expect, it } from "vitest";

import {
  formatCurrencyBRL,
  formatDateBR,
  formatPhoneBR,
  formatTimeBR,
} from "@/lib/formatters";
import {
  normalizeBrazilPhoneToE164,
  validateClinicSettingsForm,
  validatePatientForm,
} from "@/lib/validators";

describe("Formatadores pt-BR", () => {
  it("formata moeda em BRL com vírgula decimal e ponto de milhar", () => {
    expect(formatCurrencyBRL(22000)).toContain("220,00");
    expect(formatCurrencyBRL(125050)).toContain("1.250,50");
  });

  it("formata datas no padrão DD/MM/AAAA e horários HH:mm", () => {
    expect(formatDateBR("2026-12-09")).toBe("09/12/2026");
    expect(formatTimeBR("08:30:00")).toBe("08:30");
  });

  it("formata telefone brasileiro E.164", () => {
    expect(formatPhoneBR("+5511987654321")).toBe("(11) 98765-4321");
    expect(normalizeBrazilPhoneToE164("(11) 98765-4321")).toBe("+5511987654321");
  });
});

describe("Validadores de formulários", () => {
  it("valida campos obrigatórios do paciente em português", () => {
    const invalid = validatePatientForm({
      fullName: "Ab",
      phone: "123",
      email: "invalido",
      birthDate: "31/02/1990",
      insuranceName: "",
      notes: "",
    });
    expect(invalid.fullName).toBeDefined();
    expect(invalid.phone).toBeDefined();
    expect(invalid.email).toBeDefined();
    expect(invalid.birthDate).toBeDefined();

    const valid = validatePatientForm({
      fullName: "Ana Paula Ferreira",
      phone: "(11) 98765-4321",
      email: "ana@exemplo.br",
      birthDate: "15/08/1990",
      insuranceName: "Particular",
      notes: "",
    });
    expect(valid).toEqual({});
  });

  it("valida regras de configuração da clínica", () => {
    const errors = validateClinicSettingsForm({
      name: "A",
      slug: "-invalido-",
      primaryColor: "teal",
      timezone: "Mars/Olympus",
      minBookingNoticeMinutes: -1,
      minCancelNoticeMinutes: 60,
      bookingHorizonDays: 999,
      slotStepMinutes: 7,
    });
    expect(errors.name).toBeDefined();
    expect(errors.slug).toBeDefined();
    expect(errors.primaryColor).toBeDefined();
    expect(errors.timezone).toBeDefined();
    expect(errors.slotStepMinutes).toBeDefined();
    expect(errors.bookingHorizonDays).toBeDefined();
  });
});
