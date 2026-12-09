"use client";

import type { FormEvent } from "react";
import { useCallback, useEffect, useState } from "react";

import { Card, DemoNotice, ErrorState, LoadingState } from "@/components/ui/Primitives";
import { normalizeClientError } from "@/lib/errors";
import {
  type ClinicSettingsFormInput,
  type ValidationErrors,
  validateClinicSettingsForm,
} from "@/lib/validators";
import { clinicDataService } from "@/services/clinicDataService";
import type { ClinicSettings } from "@/types/clinic";

const BRAZIL_TIMEZONE_OPTIONS = [
  { value: "America/Sao_Paulo", label: "Brasília / São Paulo (America/Sao_Paulo)" },
  { value: "America/Manaus", label: "Amazonas (America/Manaus)" },
  { value: "America/Rio_Branco", label: "Acre (America/Rio_Branco)" },
  { value: "America/Noronha", label: "Fernando de Noronha (America/Noronha)" },
  { value: "America/Fortaleza", label: "Nordeste (America/Fortaleza)" },
  { value: "America/Cuiaba", label: "Mato Grosso (America/Cuiaba)" },
];

export function SettingsView() {
  const [settings, setSettings] = useState<ClinicSettings | null>(null);
  const [form, setForm] = useState<ClinicSettingsFormInput | null>(null);
  const [errors, setErrors] = useState<ValidationErrors<ClinicSettingsFormInput>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  const fetchSettings = useCallback(async (isCancelled: () => boolean) => {
    try {
      const data = await clinicDataService.getClinicSettings();
      if (!isCancelled()) {
        setSettings(data);
        setForm({
          name: data.name,
          slug: data.slug,
          primaryColor: data.primaryColor,
          timezone: data.timezone,
          minBookingNoticeMinutes: data.minBookingNoticeMinutes,
          minCancelNoticeMinutes: data.minCancelNoticeMinutes,
          bookingHorizonDays: data.bookingHorizonDays,
          slotStepMinutes: data.slotStepMinutes,
        });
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
      .getClinicSettings()
      .then((data) => {
        if (!cancelled) {
          setSettings(data);
          setForm({
            name: data.name,
            slug: data.slug,
            primaryColor: data.primaryColor,
            timezone: data.timezone,
            minBookingNoticeMinutes: data.minBookingNoticeMinutes,
            minCancelNoticeMinutes: data.minCancelNoticeMinutes,
            bookingHorizonDays: data.bookingHorizonDays,
            slotStepMinutes: data.slotStepMinutes,
          });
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
    void fetchSettings(() => false);
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!form) {
      return;
    }
    const validationErrors = validateClinicSettingsForm(form);
    setErrors(validationErrors);
    setSavedNotice(null);
    if (Object.keys(validationErrors).length > 0) {
      return;
    }
    setSavedNotice(
      "Preferências validadas nesta prévia demonstrativa (nenhuma alteração foi persistida no servidor).",
    );
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">
          Configurações da Clínica
        </h1>
        <p className="text-sm text-slate-600">
          Dados cadastrais, fuso horário IANA, regras da grade e horários de funcionamento.
        </p>
      </div>

      <DemoNotice description="Tela visual alinhada às regras do backend (fuso padrão America/Sao_Paulo, passos de grade 5/10/15/20/30/60 min e horizonte até 365 dias). As alterações ficam apenas em memória." />

      {loading ? <LoadingState label="Carregando configurações..." /> : null}
      {error ? <ErrorState message={error} onRetry={handleRetry} /> : null}

      {savedNotice ? (
        <div
          role="status"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-900"
        >
          {savedNotice}
        </div>
      ) : null}

      {!loading && !error && settings && form ? (
        <div className="grid gap-6 lg:grid-cols-3">
          <Card className="p-5 lg:col-span-2">
            <h2 className="text-base font-semibold text-slate-900">
              Identificação e Preferências Regionais
            </h2>
            <form onSubmit={handleSubmit} noValidate className="mt-4 grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="cfg-name" className="block text-xs font-semibold text-slate-700">
                  Nome da clínica *
                </label>
                <input
                  id="cfg-name"
                  type="text"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                />
                {errors.name ? (
                  <p className="mt-1 text-xs text-rose-600">{errors.name}</p>
                ) : null}
              </div>

              <div>
                <label htmlFor="cfg-slug" className="block text-xs font-semibold text-slate-700">
                  Subdomínio (slug) *
                </label>
                <input
                  id="cfg-slug"
                  type="text"
                  value={form.slug}
                  onChange={(e) => setForm({ ...form, slug: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                />
                {errors.slug ? (
                  <p className="mt-1 text-xs text-rose-600">{errors.slug}</p>
                ) : null}
              </div>

              <div>
                <label htmlFor="cfg-tz" className="block text-xs font-semibold text-slate-700">
                  Fuso horário da clínica *
                </label>
                <select
                  id="cfg-tz"
                  value={form.timezone}
                  onChange={(e) => setForm({ ...form, timezone: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                >
                  {BRAZIL_TIMEZONE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                {errors.timezone ? (
                  <p className="mt-1 text-xs text-rose-600">{errors.timezone}</p>
                ) : null}
              </div>

              <div>
                <label htmlFor="cfg-color" className="block text-xs font-semibold text-slate-700">
                  Cor primária (#RRGGBB) *
                </label>
                <input
                  id="cfg-color"
                  type="text"
                  value={form.primaryColor}
                  onChange={(e) => setForm({ ...form, primaryColor: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                />
                {errors.primaryColor ? (
                  <p className="mt-1 text-xs text-rose-600">{errors.primaryColor}</p>
                ) : null}
              </div>

              <div>
                <label htmlFor="cfg-step" className="block text-xs font-semibold text-slate-700">
                  Intervalo da grade (minutos)
                </label>
                <select
                  id="cfg-step"
                  value={form.slotStepMinutes}
                  onChange={(e) =>
                    setForm({ ...form, slotStepMinutes: Number(e.target.value) })
                  }
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                >
                  {[5, 10, 15, 20, 30, 60].map((step) => (
                    <option key={step} value={step}>
                      {step} minutos
                    </option>
                  ))}
                </select>
                {errors.slotStepMinutes ? (
                  <p className="mt-1 text-xs text-rose-600">{errors.slotStepMinutes}</p>
                ) : null}
              </div>

              <div>
                <label
                  htmlFor="cfg-horizon"
                  className="block text-xs font-semibold text-slate-700"
                >
                  Horizonte máximo (dias)
                </label>
                <input
                  id="cfg-horizon"
                  type="number"
                  min={1}
                  max={365}
                  value={form.bookingHorizonDays}
                  onChange={(e) =>
                    setForm({ ...form, bookingHorizonDays: Number(e.target.value) })
                  }
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                />
                {errors.bookingHorizonDays ? (
                  <p className="mt-1 text-xs text-rose-600">{errors.bookingHorizonDays}</p>
                ) : null}
              </div>

              <div>
                <label
                  htmlFor="cfg-notice"
                  className="block text-xs font-semibold text-slate-700"
                >
                  Antecedência mínima de agendamento (min)
                </label>
                <input
                  id="cfg-notice"
                  type="number"
                  min={0}
                  max={43200}
                  value={form.minBookingNoticeMinutes}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      minBookingNoticeMinutes: Number(e.target.value),
                    })
                  }
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                />
                {errors.minBookingNoticeMinutes ? (
                  <p className="mt-1 text-xs text-rose-600">{errors.minBookingNoticeMinutes}</p>
                ) : null}
              </div>

              <div className="flex items-end justify-end sm:col-span-2">
                <button
                  type="submit"
                  className="rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-800"
                >
                  Validar configurações (Prévia)
                </button>
              </div>
            </form>
          </Card>

          <Card className="p-5">
            <h2 className="text-base font-semibold text-slate-900">
              Horário de Funcionamento
            </h2>
            <p className="mt-1 text-xs text-slate-500">
              Padrão regional: pt-BR · DD/MM/AAAA · R$ (BRL)
            </p>
            <ul className="mt-4 space-y-2 text-xs">
              {settings.openingHours.map((item) => (
                <li
                  key={item.weekday}
                  className="flex justify-between rounded-lg bg-slate-50 px-3 py-2 text-slate-700"
                >
                  <span className="font-semibold">{item.weekdayLabel}</span>
                  <span>
                    {item.startTime} – {item.endTime}
                  </span>
                </li>
              ))}
            </ul>
            <div className="mt-4 border-t border-slate-100 pt-3 text-xs text-slate-600">
              <p className="font-semibold text-slate-800">Endereço de referência</p>
              <p className="mt-1">{settings.address}</p>
              <p className="mt-1">CNPJ: {settings.cnpj}</p>
            </div>
          </Card>
        </div>
      ) : null}
    </div>
  );
}
