"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

import {
  Card,
  DemoNotice,
  EmptyState,
  ErrorState,
  LoadingState,
  StatusBadge,
} from "@/components/ui/Primitives";
import { normalizeClientError } from "@/lib/errors";
import {
  APPOINTMENT_STATUS_LABELS,
  APPOINTMENT_STATUS_STYLES,
  cn,
  formatDateBR,
  formatTimeBR,
} from "@/lib/formatters";
import { clinicDataService } from "@/services/clinicDataService";
import type { AgendaViewMode, AppointmentPreview, Professional } from "@/types/clinic";

function getTodayIso(): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Sao_Paulo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const y = parts.find((p) => p.type === "year")?.value ?? "2026";
  const m = parts.find((p) => p.type === "month")?.value ?? "12";
  const d = parts.find((p) => p.type === "day")?.value ?? "09";
  return `${y}-${m}-${d}`;
}

function shiftIsoDate(isoDate: string, deltaDays: number): string {
  const dt = new Date(`${isoDate}T12:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() + deltaDays);
  return dt.toISOString().slice(0, 10);
}

function shiftIsoMonth(isoDate: string, deltaMonths: number): string {
  const dt = new Date(`${isoDate}T12:00:00Z`);
  dt.setUTCMonth(dt.getUTCMonth() + deltaMonths);
  return dt.toISOString().slice(0, 10);
}

function getWeekDays(anchorIso: string): string[] {
  const dt = new Date(`${anchorIso}T12:00:00Z`);
  const jsDay = dt.getUTCDay(); // 0=Sun..6=Sat
  const diffToMon = jsDay === 0 ? -6 : 1 - jsDay;
  const monday = new Date(dt);
  monday.setUTCDate(dt.getUTCDate() + diffToMon);
  return Array.from({ length: 7 }, (_, i) => {
    const d = new Date(monday);
    d.setUTCDate(monday.getUTCDate() + i);
    return d.toISOString().slice(0, 10);
  });
}

function getMonthDays(anchorIso: string): Array<string | null> {
  const parts = anchorIso.split("-");
  const year = Number(parts[0] ?? 2026);
  const month = Number(parts[1] ?? 12);
  const first = new Date(Date.UTC(year, month - 1, 1, 12, 0, 0));
  const totalDays = new Date(Date.UTC(year, month, 0, 12, 0, 0)).getUTCDate();
  const startWeekday = first.getUTCDay() === 0 ? 6 : first.getUTCDay() - 1;
  const cells: Array<string | null> = Array.from({ length: startWeekday }, () => null);
  for (let day = 1; day <= totalDays; day += 1) {
    cells.push(
      `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`,
    );
  }
  return cells;
}

const VIEW_LABELS: Record<AgendaViewMode, string> = {
  day: "Diária",
  week: "Semanal",
  month: "Mensal",
};

const WEEK_HEADERS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"];

export function AgendaView() {
  const [todayIso] = useState<string>(getTodayIso);
  const [selectedDate, setSelectedDate] = useState<string>(todayIso);
  const [viewMode, setViewMode] = useState<AgendaViewMode>("day");
  const [selectedProfId, setSelectedProfId] = useState<string>("all");
  const [professionals, setProfessionals] = useState<Professional[]>([]);
  const [appointments, setAppointments] = useState<AppointmentPreview[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchAgenda = useCallback(async (isCancelled: () => boolean) => {
    try {
      const [profs, appts] = await Promise.all([
        clinicDataService.listProfessionals(),
        clinicDataService.listAppointments(todayIso),
      ]);
      if (!isCancelled()) {
        setProfessionals(profs);
        setAppointments(appts);
        setError(null);
        setLoading(false);
      }
    } catch (err) {
      if (!isCancelled()) {
        setError(normalizeClientError(err));
        setLoading(false);
      }
    }
  }, [todayIso]);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      clinicDataService.listProfessionals(),
      clinicDataService.listAppointments(todayIso),
    ])
      .then(([profs, appts]) => {
        if (!cancelled) {
          setProfessionals(profs);
          setAppointments(appts);
          setError(null);
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(normalizeClientError(err));
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [todayIso]);

  const handleRetry = () => {
    setLoading(true);
    setError(null);
    void fetchAgenda(() => false);
  };

  const filteredAppointments = useMemo(
    () =>
      appointments.filter(
        (item) => selectedProfId === "all" || item.professionalId === selectedProfId,
      ),
    [appointments, selectedProfId],
  );

  const dayAppointments = useMemo(
    () => filteredAppointments.filter((item) => item.dateIso === selectedDate),
    [filteredAppointments, selectedDate],
  );

  const daySlots = useMemo(
    () =>
      clinicDataService.getMockAvailabilityForDay(
        selectedDate,
        selectedProfId,
        appointments,
      ),
    [appointments, selectedDate, selectedProfId],
  );

  const weekDays = useMemo(() => getWeekDays(selectedDate), [selectedDate]);
  const monthCells = useMemo(() => getMonthDays(selectedDate), [selectedDate]);

  const handleNavigate = (direction: -1 | 1) => {
    if (viewMode === "day") {
      setSelectedDate((prev) => shiftIsoDate(prev, direction));
    } else if (viewMode === "week") {
      setSelectedDate((prev) => shiftIsoDate(prev, direction * 7));
    } else {
      setSelectedDate((prev) => shiftIsoMonth(prev, direction));
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Agenda Clínica</h1>
          <p className="text-sm text-slate-600">
            Visualização diária, semanal e mensal de horários livres e ocupados.
          </p>
        </div>
        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1">
          {(["day", "week", "month"] as AgendaViewMode[]).map((mode) => (
            <button
              key={mode}
              type="button"
              onClick={() => setViewMode(mode)}
              className={cn(
                "rounded-md px-3 py-1.5 text-xs font-semibold transition",
                viewMode === mode
                  ? "bg-teal-700 text-white"
                  : "text-slate-600 hover:bg-slate-100",
              )}
            >
              {VIEW_LABELS[mode]}
            </button>
          ))}
        </div>
      </div>

      <DemoNotice description="Agenda em modo demonstrativo com horários simulados. A criação e persistência real de agendamentos faz parte do Bloco 3C.3 (ainda não iniciado)." />

      <Card className="p-4">
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => handleNavigate(-1)}
              aria-label="Período anterior"
              className="rounded-lg border border-slate-300 bg-white p-2 text-slate-700 hover:bg-slate-50"
            >
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => setSelectedDate(todayIso)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              Hoje
            </button>
            <button
              type="button"
              onClick={() => handleNavigate(1)}
              aria-label="Próximo período"
              className="rounded-lg border border-slate-300 bg-white p-2 text-slate-700 hover:bg-slate-50"
            >
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </button>
            <span className="ml-2 text-sm font-semibold text-slate-900">
              {formatDateBR(selectedDate)}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <label htmlFor="agenda-prof-filter" className="text-xs font-medium text-slate-600">
              Profissional:
            </label>
            <select
              id="agenda-prof-filter"
              value={selectedProfId}
              onChange={(event) => setSelectedProfId(event.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-800 focus:border-teal-600 focus:outline-none"
            >
              <option value="all">Todos os profissionais</option>
              {professionals.map((prof) => (
                <option key={prof.id} value={prof.id}>
                  {prof.displayName} ({prof.specialty})
                </option>
              ))}
            </select>
          </div>
        </div>
      </Card>

      {loading ? <LoadingState label="Carregando agenda..." /> : null}
      {error ? <ErrorState message={error} onRetry={handleRetry} /> : null}

      {!loading && !error && viewMode === "day" ? (
        <div className="grid gap-6 lg:grid-cols-3">
          <Card className="p-5 lg:col-span-2">
            <h2 className="text-base font-semibold text-slate-900">
              Agendamentos de {formatDateBR(selectedDate)}
            </h2>
            <div className="mt-4 space-y-3">
              {dayAppointments.length === 0 ? (
                <EmptyState
                  title="Sem agendamentos nesta data"
                  description="Nenhum atendimento simulado encontrado para o filtro selecionado."
                />
              ) : (
                dayAppointments.map((item) => (
                  <div
                    key={item.id}
                    className="flex flex-col justify-between gap-3 rounded-lg border border-slate-200 p-4 sm:flex-row sm:items-center"
                  >
                    <div>
                      <p className="text-sm font-semibold text-slate-900">
                        {formatTimeBR(item.startTime)} – {formatTimeBR(item.endTime)} ·{" "}
                        {item.patientName}
                      </p>
                      <p className="mt-0.5 text-xs text-slate-600">
                        {item.professionalName} · {item.serviceName} · {item.roomName}
                      </p>
                    </div>
                    <StatusBadge className={APPOINTMENT_STATUS_STYLES[item.status]}>
                      {APPOINTMENT_STATUS_LABELS[item.status]}
                    </StatusBadge>
                  </div>
                ))
              )}
            </div>
          </Card>

          <Card className="p-5">
            <h2 className="text-base font-semibold text-slate-900">Grade de horários (Prévia)</h2>
            <p className="mt-1 text-xs text-slate-500">
              Horários livres e ocupados calculados sobre os dados simulados do dia.
            </p>
            <div className="mt-4 grid grid-cols-2 gap-2">
              {daySlots.map((slot) => (
                <div
                  key={slot.time}
                  className={cn(
                    "rounded-lg border px-3 py-2 text-center text-xs font-medium",
                    slot.available
                      ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                      : "border-slate-200 bg-slate-100 text-slate-500 line-through",
                  )}
                >
                  {slot.time} · {slot.available ? "Livre" : "Ocupado"}
                </div>
              ))}
            </div>
          </Card>
        </div>
      ) : null}

      {!loading && !error && viewMode === "week" ? (
        <div className="grid gap-3 md:grid-cols-7">
          {weekDays.map((dayIso) => {
            const items = filteredAppointments.filter((a) => a.dateIso === dayIso);
            const isSelected = dayIso === selectedDate;
            return (
              <Card
                key={dayIso}
                className={cn("p-3", isSelected && "ring-2 ring-teal-600")}
              >
                <button
                  type="button"
                  onClick={() => {
                    setSelectedDate(dayIso);
                    setViewMode("day");
                  }}
                  className="w-full text-left"
                >
                  <p className="text-xs font-semibold text-slate-800">
                    {formatDateBR(dayIso)}
                  </p>
                  <p className="text-[11px] text-slate-500">
                    {items.length} atendimento(s)
                  </p>
                </button>
                <div className="mt-3 space-y-2">
                  {items.map((item) => (
                    <div
                      key={item.id}
                      className="rounded-md border border-slate-200 bg-slate-50 p-2 text-xs"
                    >
                      <p className="font-semibold text-slate-800">
                        {formatTimeBR(item.startTime)}
                      </p>
                      <p className="truncate text-slate-600">{item.patientName}</p>
                    </div>
                  ))}
                </div>
              </Card>
            );
          })}
        </div>
      ) : null}

      {!loading && !error && viewMode === "month" ? (
        <Card className="p-4">
          <div className="grid grid-cols-7 gap-2 text-center text-xs font-semibold text-slate-500">
            {WEEK_HEADERS.map((h) => (
              <div key={h} className="py-1">
                {h}
              </div>
            ))}
          </div>
          <div className="mt-2 grid grid-cols-7 gap-2">
            {monthCells.map((cellIso, idx) => {
              if (!cellIso) {
                return <div key={`empty-${idx}`} className="h-20 rounded-lg bg-slate-50/50" />;
              }
              const count = filteredAppointments.filter((a) => a.dateIso === cellIso).length;
              const isSelected = cellIso === selectedDate;
              return (
                <button
                  key={cellIso}
                  type="button"
                  onClick={() => {
                    setSelectedDate(cellIso);
                    setViewMode("day");
                  }}
                  className={cn(
                    "flex h-14 flex-col items-start justify-between overflow-hidden rounded-lg border p-1 text-left transition hover:bg-teal-50/50 sm:h-20 sm:p-2",
                    isSelected
                      ? "border-teal-600 bg-teal-50"
                      : "border-slate-200 bg-white",
                  )}
                >
                  <span className="text-xs font-semibold text-slate-800">
                    {cellIso.slice(8, 10)}
                  </span>
                  {count > 0 ? (
                    <span className="max-w-full truncate rounded bg-teal-100 px-1 py-0.5 text-[10px] font-medium text-teal-800 sm:px-1.5 sm:text-[11px]">
                      {count}
                      <span className="hidden sm:inline"> agend.</span>
                    </span>
                  ) : null}
                </button>
              );
            })}
          </div>
        </Card>
      ) : null}
    </div>
  );
}
