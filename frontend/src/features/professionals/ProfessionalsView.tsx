"use client";

import { useCallback, useEffect, useState } from "react";
import { Clock, Mail, Stethoscope } from "lucide-react";

import {
  Card,
  DemoNotice,
  EmptyState,
  ErrorState,
  LoadingState,
  StatusBadge,
} from "@/components/ui/Primitives";
import { normalizeClientError } from "@/lib/errors";
import { clinicDataService } from "@/services/clinicDataService";
import type { Professional } from "@/types/clinic";

export function ProfessionalsView() {
  const [professionals, setProfessionals] = useState<Professional[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchProfessionals = useCallback(async (isCancelled: () => boolean) => {
    try {
      const data = await clinicDataService.listProfessionals();
      if (!isCancelled()) {
        setProfessionals(data);
        setError(null);
        setLoading(false);
      }
    } catch (err) {
      if (!isCancelled()) {
        setError(normalizeClientError(err));
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    clinicDataService
      .listProfessionals()
      .then((data) => {
        if (!cancelled) {
          setProfessionals(data);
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
  }, []);

  const handleRetry = () => {
    setLoading(true);
    setError(null);
    void fetchProfessionals(() => false);
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Profissionais</h1>
        <p className="text-sm text-slate-600">
          Corpo clínico, especialidades, registros profissionais e grade de expediente.
        </p>
      </div>

      <DemoNotice description="Dados de profissionais e expedientes exibidos em modo demonstrativo, compatíveis com a estrutura de cadastro do sistema." />

      {loading ? <LoadingState label="Carregando profissionais..." /> : null}
      {error ? <ErrorState message={error} onRetry={handleRetry} /> : null}

      {!loading && !error ? (
        professionals.length === 0 ? (
          <EmptyState
            title="Nenhum profissional cadastrado"
            description="Cadastre profissionais e vincule especialidades para liberar a agenda."
          />
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {professionals.map((prof) => (
              <Card key={prof.id} className="p-5">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-3">
                    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-teal-50 text-teal-700">
                      <Stethoscope className="h-5 w-5" aria-hidden="true" />
                    </div>
                    <div>
                      <h2 className="text-base font-semibold text-slate-900">
                        {prof.displayName}
                      </h2>
                      <p className="text-xs font-medium text-teal-800">{prof.specialty}</p>
                      <p className="mt-0.5 text-xs text-slate-500">{prof.councilCode}</p>
                    </div>
                  </div>
                  <StatusBadge
                    className={
                      prof.active
                        ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                        : "border-slate-200 bg-slate-100 text-slate-600"
                    }
                  >
                    {prof.active ? "Ativo" : "Inativo"}
                  </StatusBadge>
                </div>

                <div className="mt-4 flex items-center gap-2 text-xs text-slate-600">
                  <Mail className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                  <span>{prof.email}</span>
                </div>

                <div className="mt-4 border-t border-slate-100 pt-3">
                  <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                    <Clock className="h-3.5 w-3.5 text-teal-700" aria-hidden="true" />
                    Horários de atendimento ({prof.serviceIds.length} serviço(s) vinculado(s))
                  </p>
                  <ul className="mt-2 space-y-1 text-xs text-slate-600">
                    {prof.workingHours.map((wh) => (
                      <li
                        key={`${prof.id}-${wh.weekday}`}
                        className="flex justify-between rounded bg-slate-50 px-2.5 py-1"
                      >
                        <span className="font-medium text-slate-700">{wh.weekdayLabel}</span>
                        <span>
                          {wh.startTime} às {wh.endTime}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              </Card>
            ))}
          </div>
        )
      ) : null}
    </div>
  );
}
