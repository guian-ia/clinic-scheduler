export interface PatientFormInput {
  fullName: string;
  phone: string;
  email: string;
  birthDate: string;
  insuranceName: string;
  notes: string;
}

export interface ClinicSettingsFormInput {
  name: string;
  slug: string;
  primaryColor: string;
  timezone: string;
  minBookingNoticeMinutes: number;
  minCancelNoticeMinutes: number;
  bookingHorizonDays: number;
  slotStepMinutes: number;
}

export type ValidationErrors<T> = Partial<Record<keyof T, string>>;

export function normalizeBrazilPhoneToE164(raw: string): string | null {
  const digits = raw.replace(/\D/g, "");
  if (digits.length === 10 || digits.length === 11) {
    return `+55${digits}`;
  }
  if (digits.startsWith("55") && (digits.length === 12 || digits.length === 13)) {
    return `+${digits}`;
  }
  return null;
}

export function validatePatientForm(
  input: PatientFormInput,
): ValidationErrors<PatientFormInput> {
  const errors: ValidationErrors<PatientFormInput> = {};

  if (input.fullName.trim().length < 3) {
    errors.fullName = "Informe o nome completo com pelo menos 3 caracteres.";
  }

  if (normalizeBrazilPhoneToE164(input.phone) === null) {
    errors.phone = "Informe um telefone brasileiro válido com DDD (10 ou 11 dígitos).";
  }

  const emailTrimmed = input.email.trim();
  if (emailTrimmed.length > 0 && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(emailTrimmed)) {
    errors.email = "Informe um e-mail válido.";
  }

  if (input.birthDate.trim().length > 0) {
    const match = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(input.birthDate.trim());
    if (!match) {
      errors.birthDate = "Use o formato DD/MM/AAAA.";
    } else {
      const day = Number(match[1]);
      const month = Number(match[2]);
      const year = Number(match[3]);
      const dt = new Date(year, month - 1, day);
      const valid =
        dt.getFullYear() === year &&
        dt.getMonth() === month - 1 &&
        dt.getDate() === day &&
        year >= 1900 &&
        dt <= new Date();
      if (!valid) {
        errors.birthDate = "Data de nascimento inválida.";
      }
    }
  }

  return errors;
}

const VALID_STEPS = new Set([5, 10, 15, 20, 30, 60]);
const VALID_TIMEZONES = new Set([
  "America/Sao_Paulo",
  "America/Manaus",
  "America/Rio_Branco",
  "America/Noronha",
  "America/Fortaleza",
  "America/Recife",
  "America/Bahia",
  "America/Cuiaba",
]);

export function validateClinicSettingsForm(
  input: ClinicSettingsFormInput,
): ValidationErrors<ClinicSettingsFormInput> {
  const errors: ValidationErrors<ClinicSettingsFormInput> = {};

  if (input.name.trim().length < 2 || input.name.trim().length > 120) {
    errors.name = "O nome da clínica deve ter entre 2 e 120 caracteres.";
  }

  if (!/^[a-z0-9]([a-z0-9-]{1,38}[a-z0-9])$/.test(input.slug.trim())) {
    errors.slug =
      "O identificador (slug) deve ter entre 3 e 40 caracteres [a-z0-9-], sem hífen nas pontas.";
  }

  if (!/^#[0-9a-fA-F]{6}$/.test(input.primaryColor.trim())) {
    errors.primaryColor = "A cor primária deve estar no formato hexadecimal #RRGGBB.";
  }

  if (!VALID_TIMEZONES.has(input.timezone)) {
    errors.timezone = "Selecione um fuso horário brasileiro válido.";
  }

  if (input.minBookingNoticeMinutes < 0 || input.minBookingNoticeMinutes > 43200) {
    errors.minBookingNoticeMinutes = "Antecedência mínima deve ficar entre 0 e 43.200 minutos.";
  }

  if (input.bookingHorizonDays < 1 || input.bookingHorizonDays > 365) {
    errors.bookingHorizonDays = "Horizonte de agendamento deve ficar entre 1 e 365 dias.";
  }

  if (!VALID_TIMEZONES.has(input.timezone)) {
    errors.timezone = "Selecione um fuso horário válido.";
  }

  if (!VALID_STEPS.has(input.slotStepMinutes)) {
    errors.slotStepMinutes = "O intervalo da grade deve ser 5, 10, 15, 20, 30 ou 60 minutos.";
  }

  return errors;
}
