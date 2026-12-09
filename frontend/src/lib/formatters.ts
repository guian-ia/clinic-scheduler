import type { AppointmentStatus, DemoRole } from "@/types/clinic";

const BRAZIL_TZ = "America/Sao_Paulo";

export function cn(...classes: Array<string | false | null | undefined>): string {
  return classes.filter(Boolean).join(" ");
}

export function formatCurrencyBRL(cents: number): string {
  return new Intl.NumberFormat("pt-BR", {
    style: "currency",
    currency: "BRL",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(cents / 100);
}

export function formatDateBR(isoDate: string): string {
  const parts = isoDate.split("-");
  if (parts.length === 3 && parts[0] && parts[1] && parts[2]) {
    const [year, month, day] = parts;
    return `${day.padStart(2, "0")}/${month.padStart(2, "0")}/${year}`;
  }
  const parsed = new Date(isoDate);
  if (Number.isNaN(parsed.getTime())) {
    return isoDate;
  }
  return new Intl.DateTimeFormat("pt-BR", {
    timeZone: BRAZIL_TZ,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  }).format(parsed);
}

export function formatTimeBR(timeOrIso: string): string {
  if (/^\d{2}:\d{2}(:\d{2})?$/.test(timeOrIso)) {
    return timeOrIso.slice(0, 5);
  }
  const parsed = new Date(timeOrIso);
  if (Number.isNaN(parsed.getTime())) {
    return timeOrIso;
  }
  return new Intl.DateTimeFormat("pt-BR", {
    timeZone: BRAZIL_TZ,
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(parsed);
}

export function formatPhoneBR(phoneE164: string): string {
  const digits = phoneE164.replace(/\D/g, "");
  if (digits.startsWith("55") && digits.length === 13) {
    const ddd = digits.slice(2, 4);
    const part1 = digits.slice(4, 9);
    const part2 = digits.slice(9, 13);
    return `(${ddd}) ${part1}-${part2}`;
  }
  if (digits.startsWith("55") && digits.length === 12) {
    const ddd = digits.slice(2, 4);
    const part1 = digits.slice(4, 8);
    const part2 = digits.slice(8, 12);
    return `(${ddd}) ${part1}-${part2}`;
  }
  return phoneE164;
}

export const APPOINTMENT_STATUS_LABELS: Record<AppointmentStatus, string> = {
  pendente: "Pendente",
  confirmado: "Confirmado",
  aguardando_atendimento: "Aguardando atendimento",
  em_atendimento: "Em atendimento",
  concluido: "Concluído",
  cancelado: "Cancelado",
  nao_compareceu: "Não compareceu",
};

export const APPOINTMENT_STATUS_STYLES: Record<AppointmentStatus, string> = {
  pendente: "bg-amber-50 text-amber-800 border-amber-200",
  confirmado: "bg-emerald-50 text-emerald-800 border-emerald-200",
  aguardando_atendimento: "bg-sky-50 text-sky-800 border-sky-200",
  em_atendimento: "bg-indigo-50 text-indigo-800 border-indigo-200",
  concluido: "bg-slate-100 text-slate-700 border-slate-200",
  cancelado: "bg-rose-50 text-rose-800 border-rose-200",
  nao_compareceu: "bg-orange-50 text-orange-800 border-orange-200",
};

export const DEMO_ROLE_LABELS: Record<DemoRole, string> = {
  clinic_admin: "Administrador da Clínica",
  receptionist: "Recepção",
  professional: "Profissional de Saúde",
};
