"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import {
  Card,
  DemoNotice,
  EmptyState,
  ErrorState,
  LoadingState,
  StatusBadge,
} from "@/components/ui/Primitives";
import { normalizeClientError } from "@/lib/errors";
import { formatCurrencyBRL } from "@/lib/formatters";
import { clinicDataService } from "@/services/clinicDataService";
import type { ServiceItem } from "@/types/clinic";

export function ServicesView() {
  const [services, setServices] = useState<ServiceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [onlyActive, setOnlyActive] = useState(false);

  const fetchServices = useCallback(async (isCancelled: () => boolean) => {
    try {
      const data = await clinicDataService.listServices();
      if (!isCancelled()) {
        setServices(data);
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
      .listServices()
      .then((data) => {
        if (!cancelled) {
          setServices(data);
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
    void fetchServices(() => false);
  };

  const visibleServices = useMemo(
    () => (onlyActive ? services.filter((s) => s.active) : services),
    [services, onlyActive],
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">
            Serviços e Procedimentos
          </h1>
          <p className="text-sm text-slate-600">
            Catálogo com duração clínica, intervalo de preparo e valores de referência.
          </p>
        </div>
        <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700">
          <input
            type="checkbox"
            checked={onlyActive}
            onChange={(e) => setOnlyActive(e.target.checked)}
            className="h-4 w-4 rounded border-slate-300 text-teal-700 focus:ring-teal-600"
          />
          Exibir apenas ativos
        </label>
      </div>

      <DemoNotice description="Catálogo exibido com dados simulados em reais (R$), respeitando os campos do modelo de serviços da clínica." />

      {loading ? <LoadingState label="Carregando catálogo de serviços..." /> : null}
      {error ? <ErrorState message={error} onRetry={handleRetry} /> : null}

      {!loading && !error ? (
        visibleServices.length === 0 ? (
          <EmptyState
            title="Nenhum serviço encontrado"
            description="Ajuste o filtro acima para visualizar também os serviços inativos."
          />
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {visibleServices.map((svc) => (
              <Card key={svc.id} className="flex flex-col justify-between p-5">
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <h2 className="text-base font-semibold text-slate-900">{svc.name}</h2>
                    <StatusBadge
                      className={
                        svc.active
                          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                          : "border-slate-200 bg-slate-100 text-slate-600"
                      }
                    >
                      {svc.active ? "Ativo" : "Inativo"}
                    </StatusBadge>
                  </div>
                  <p className="mt-2 text-sm text-slate-600">{svc.description}</p>
                </div>

                <dl className="mt-5 grid grid-cols-3 gap-2 border-t border-slate-100 pt-3 text-xs">
                  <div>
                    <dt className="text-slate-500">Duração</dt>
                    <dd className="mt-0.5 font-semibold text-slate-900">
                      {svc.durationMinutes} min
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Intervalo</dt>
                    <dd className="mt-0.5 font-semibold text-slate-900">
                      {svc.bufferMinutes} min
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Valor</dt>
                    <dd className="mt-0.5 font-semibold text-teal-800">
                      {formatCurrencyBRL(svc.priceCents)}
                    </dd>
                  </div>
                </dl>
              </Card>
            ))}
          </div>
        )
      ) : null}
    </div>
  );
}
