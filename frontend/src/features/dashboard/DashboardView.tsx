"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  CalendarCheck2,
  CalendarClock,
  CalendarX2,
  Clock3,
  Stethoscope,
  Users,
} from "lucide-react";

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
  formatDateBR,
  formatTimeBR,
} from "@/lib/formatters";
import { clinicDataService } from "@/services/clinicDataService";
import type { DashboardMetrics } from "@/types/clinic";

function getTodayIsoInSaoPaulo(): string {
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

export function DashboardView() {
  const [todayIso] = useState<string>(getTodayIsoInSaoPaulo);
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchMetrics = useCallback(async (isCancelled: () => boolean) => {
    try {
      const data = await clinicDataService.getDashboardMetrics(todayIso);
      if (!isCancelled()) {
        setMetrics(data);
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
    clinicDataService
      .getDashboardMetrics(todayIso)
      .then((data) => {
        if (!cancelled) {
          setMetrics(data);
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
    void fetchMetrics(() => false);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">
            Painel da Clínica
          </h1>
          <p className="text-sm text-slate-600">
            Resumo operacional de {formatDateBR(todayIso)} (fuso America/Sao_Paulo).
          </p>
        </div>
        <Link
          href="/agenda"
          className="inline-flex items-center justify-center rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-800"
        >
          Abrir Agenda
        </Link>
      </div>

      <DemoNotice description="Os indicadores e próximos atendimentos abaixo utilizam dados simulados para demonstração visual. Nenhuma leitura ou gravação está conectada ao banco de produção." />

      {loading ? <LoadingState label="Carregando indicadores da clínica..." /> : null}
      {error ? <ErrorState message={error} onRetry={handleRetry} /> : null}

      {!loading && !error && metrics ? (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            <Card className="p-5">
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium text-slate-600">Agendamentos do dia</p>
                <CalendarClock className="h-5 w-5 text-teal-700" aria-hidden="true" />
              </div>
              <p className="mt-3 text-3xl font-bold text-slate-900">{metrics.todayTotal}</p>
              <p className="mt-1 text-xs text-slate-500">Total previsto para hoje (simulado)</p>
            </Card>

            <Card className="p-5">
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium text-slate-600">Confirmados / em fluxo</p>
                <CalendarCheck2 className="h-5 w-5 text-emerald-700" aria-hidden="true" />
              </div>
              <p className="mt-3 text-3xl font-bold text-emerald-700">
                {metrics.confirmedCount}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Confirmados, aguardando e em atendimento
              </p>
            </Card>

            <Card className="p-5">
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium text-slate-600">Pendentes de confirmação</p>
                <Clock3 className="h-5 w-5 text-amber-600" aria-hidden="true" />
              </div>
              <p className="mt-3 text-3xl font-bold text-amber-700">{metrics.pendingCount}</p>
              <p className="mt-1 text-xs text-slate-500">Aguardando resposta do paciente</p>
            </Card>

            <Card className="p-5">
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium text-slate-600">Cancelamentos</p>
                <CalendarX2 className="h-5 w-5 text-rose-600" aria-hidden="true" />
              </div>
              <p className="mt-3 text-3xl font-bold text-rose-700">{metrics.cancelledCount}</p>
              <p className="mt-1 text-xs text-slate-500">Cancelados ou não compareceram hoje</p>
            </Card>

            <Card className="p-5">
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium text-slate-600">Pacientes cadastrados</p>
                <Users className="h-5 w-5 text-sky-700" aria-hidden="true" />
              </div>
              <p className="mt-3 text-3xl font-bold text-slate-900">{metrics.totalPatients}</p>
              <p className="mt-1 text-xs text-slate-500">Base de demonstração</p>
            </Card>

            <Card className="p-5">
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium text-slate-600">Profissionais ativos</p>
                <Stethoscope className="h-5 w-5 text-indigo-700" aria-hidden="true" />
              </div>
              <p className="mt-3 text-3xl font-bold text-slate-900">
                {metrics.activeProfessionals}
              </p>
              <p className="mt-1 text-xs text-slate-500">Com agenda configurada</p>
            </Card>
          </div>

          <Card className="overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Próximos atendimentos do dia
                </h2>
                <p className="text-xs text-slate-500">
                  Visualização demonstrativa em ordem cronológica
                </p>
              </div>
              <Link
                href="/agenda"
                className="text-xs font-semibold text-teal-700 hover:text-teal-800"
              >
                Ver agenda completa →
              </Link>
            </div>

            {metrics.upcomingAppointments.length === 0 ? (
              <div className="p-5">
                <EmptyState
                  title="Nenhum atendimento pendente para hoje"
                  description="Todos os atendimentos simulados de hoje já foram concluídos ou cancelados."
                />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-5 py-3">Horário</th>
                      <th className="px-5 py-3">Paciente</th>
                      <th className="px-5 py-3">Profissional</th>
                      <th className="px-5 py-3">Serviço</th>
                      <th className="px-5 py-3">Sala</th>
                      <th className="px-5 py-3">Situação</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 bg-white">
                    {metrics.upcomingAppointments.map((item) => (
                      <tr key={item.id} className="hover:bg-slate-50/70">
                        <td className="whitespace-nowrap px-5 py-3.5 font-medium text-slate-900">
                          {formatTimeBR(item.startTime)} – {formatTimeBR(item.endTime)}
                        </td>
                        <td className="px-5 py-3.5 font-medium text-slate-800">
                          {item.patientName}
                        </td>
                        <td className="px-5 py-3.5 text-slate-600">{item.professionalName}</td>
                        <td className="px-5 py-3.5 text-slate-600">{item.serviceName}</td>
                        <td className="whitespace-nowrap px-5 py-3.5 text-slate-600">
                          {item.roomName}
                        </td>
                        <td className="whitespace-nowrap px-5 py-3.5">
                          <StatusBadge className={APPOINTMENT_STATUS_STYLES[item.status]}>
                            {APPOINTMENT_STATUS_LABELS[item.status]}
                          </StatusBadge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      ) : null}
    </div>
  );
}
