"use client";

import type { FormEvent } from "react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Plus, Search, X } from "lucide-react";

import {
  Card,
  DemoNotice,
  EmptyState,
  ErrorState,
  LoadingState,
  StatusBadge,
} from "@/components/ui/Primitives";
import { normalizeClientError } from "@/lib/errors";
import { formatDateBR, formatPhoneBR } from "@/lib/formatters";
import {
  type PatientFormInput,
  type ValidationErrors,
  normalizeBrazilPhoneToE164,
  validatePatientForm,
} from "@/lib/validators";
import { clinicDataService } from "@/services/clinicDataService";
import type { Patient } from "@/types/clinic";

const INITIAL_FORM: PatientFormInput = {
  fullName: "",
  phone: "",
  email: "",
  birthDate: "",
  insuranceName: "Particular",
  notes: "",
};

export function PatientsView() {
  const [patients, setPatients] = useState<Patient[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [statusFilter, setStatusFilter] = useState<"todos" | "ativo" | "inativo">("todos");
  const [selectedPatient, setSelectedPatient] = useState<Patient | null>(null);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [form, setForm] = useState<PatientFormInput>(INITIAL_FORM);
  const [formErrors, setFormErrors] = useState<ValidationErrors<PatientFormInput>>({});
  const [feedbackMessage, setFeedbackMessage] = useState<string | null>(null);

  const fetchPatients = useCallback(async (isCancelled: () => boolean) => {
    try {
      const data = await clinicDataService.listPatients();
      if (!isCancelled()) {
        setPatients(data);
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
      .listPatients()
      .then((data) => {
        if (!cancelled) {
          setPatients(data);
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
    void fetchPatients(() => false);
  };

  const filteredPatients = useMemo(() => {
    const query = searchTerm.trim().toLowerCase();
    return patients.filter((patient) => {
      if (statusFilter !== "todos" && patient.status !== statusFilter) {
        return false;
      }
      if (!query) {
        return true;
      }
      return (
        patient.fullName.toLowerCase().includes(query) ||
        patient.email.toLowerCase().includes(query) ||
        patient.phoneE164.includes(query) ||
        formatPhoneBR(patient.phoneE164).includes(query)
      );
    });
  }, [patients, searchTerm, statusFilter]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const errors = validatePatientForm(form);
    setFormErrors(errors);
    if (Object.keys(errors).length > 0) {
      return;
    }

    const phoneE164 = normalizeBrazilPhoneToE164(form.phone) ?? "+5511900000000";
    let birthIso = "";
    if (form.birthDate.trim()) {
      const [dd, mm, yyyy] = form.birthDate.trim().split("/");
      birthIso = `${yyyy}-${mm}-${dd}`;
    }

    const created: Patient = {
      id: `pat-demo-${Date.now()}`,
      fullName: form.fullName.trim(),
      phoneE164,
      email: form.email.trim(),
      birthDate: birthIso || "1990-01-01",
      insuranceName: form.insuranceName.trim() || "Particular",
      status: "ativo",
      lastVisitAt: null,
      notes: form.notes.trim(),
    };

    setPatients((prev) => [created, ...prev]);
    setForm(INITIAL_FORM);
    setShowCreateForm(false);
    setFeedbackMessage(
      `Paciente "${created.fullName}" adicionado apenas em memória nesta prévia demonstrativa (não salvo no banco de dados).`,
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Pacientes</h1>
          <p className="text-sm text-slate-600">
            Pesquisa, visualização de detalhes e formulário de cadastro demonstrativo.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setShowCreateForm((prev) => !prev);
            setFeedbackMessage(null);
          }}
          className="inline-flex items-center justify-center gap-2 rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-800"
        >
          <Plus className="h-4 w-4" aria-hidden="true" />
          Novo paciente (Prévia)
        </button>
      </div>

      <DemoNotice description="Listagem e cadastro funcionam exclusivamente em memória para validação visual. Nenhuma informação pessoal é enviada ao servidor nesta prévia." />

      {feedbackMessage ? (
        <div
          role="status"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-900"
        >
          {feedbackMessage}
        </div>
      ) : null}

      {showCreateForm ? (
        <Card className="p-5">
          <div className="flex items-center justify-between border-b border-slate-200 pb-3">
            <h2 className="text-base font-semibold text-slate-900">
              Cadastro demonstrativo de paciente
            </h2>
            <button
              type="button"
              onClick={() => setShowCreateForm(false)}
              aria-label="Fechar formulário"
              className="rounded-lg p-1 text-slate-500 hover:bg-slate-100"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          <form onSubmit={handleSubmit} noValidate className="mt-4 grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="pat-name" className="block text-xs font-semibold text-slate-700">
                Nome completo *
              </label>
              <input
                id="pat-name"
                type="text"
                value={form.fullName}
                onChange={(e) => setForm({ ...form, fullName: e.target.value })}
                placeholder="Ex.: Ana Paula Ferreira"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
              {formErrors.fullName ? (
                <p className="mt-1 text-xs text-rose-600">{formErrors.fullName}</p>
              ) : null}
            </div>

            <div>
              <label htmlFor="pat-phone" className="block text-xs font-semibold text-slate-700">
                Telefone (DDD + número) *
              </label>
              <input
                id="pat-phone"
                type="tel"
                value={form.phone}
                onChange={(e) => setForm({ ...form, phone: e.target.value })}
                placeholder="(11) 98765-4321"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
              {formErrors.phone ? (
                <p className="mt-1 text-xs text-rose-600">{formErrors.phone}</p>
              ) : null}
            </div>

            <div>
              <label htmlFor="pat-email" className="block text-xs font-semibold text-slate-700">
                E-mail
              </label>
              <input
                id="pat-email"
                type="email"
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
                placeholder="paciente@exemplo.br"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
              {formErrors.email ? (
                <p className="mt-1 text-xs text-rose-600">{formErrors.email}</p>
              ) : null}
            </div>

            <div>
              <label htmlFor="pat-birth" className="block text-xs font-semibold text-slate-700">
                Data de nascimento (DD/MM/AAAA)
              </label>
              <input
                id="pat-birth"
                type="text"
                value={form.birthDate}
                onChange={(e) => setForm({ ...form, birthDate: e.target.value })}
                placeholder="15/08/1990"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
              {formErrors.birthDate ? (
                <p className="mt-1 text-xs text-rose-600">{formErrors.birthDate}</p>
              ) : null}
            </div>

            <div>
              <label
                htmlFor="pat-insurance"
                className="block text-xs font-semibold text-slate-700"
              >
                Convênio
              </label>
              <input
                id="pat-insurance"
                type="text"
                value={form.insuranceName}
                onChange={(e) => setForm({ ...form, insuranceName: e.target.value })}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="pat-notes" className="block text-xs font-semibold text-slate-700">
                Observações clínicas
              </label>
              <input
                id="pat-notes"
                type="text"
                value={form.notes}
                onChange={(e) => setForm({ ...form, notes: e.target.value })}
                placeholder="Preferências de horário ou observações"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
            </div>

            <div className="flex justify-end gap-2 sm:col-span-2">
              <button
                type="button"
                onClick={() => setShowCreateForm(false)}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancelar
              </button>
              <button
                type="submit"
                className="rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800"
              >
                Simular cadastro
              </button>
            </div>
          </form>
        </Card>
      ) : null}

      <Card className="p-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative flex-1">
            <Search
              className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400"
              aria-hidden="true"
            />
            <input
              type="search"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              placeholder="Buscar por nome, e-mail ou telefone..."
              aria-label="Buscar pacientes"
              className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-sm focus:border-teal-600 focus:outline-none"
            />
          </div>
          <select
            value={statusFilter}
            onChange={(e) =>
              setStatusFilter(e.target.value as "todos" | "ativo" | "inativo")
            }
            aria-label="Filtrar por situação"
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 focus:border-teal-600 focus:outline-none"
          >
            <option value="todos">Todos os cadastros</option>
            <option value="ativo">Somente ativos</option>
            <option value="inativo">Somente inativos</option>
          </select>
        </div>
      </Card>

      {loading ? <LoadingState label="Carregando lista de pacientes..." /> : null}
      {error ? <ErrorState message={error} onRetry={handleRetry} /> : null}

      {!loading && !error ? (
        filteredPatients.length === 0 ? (
          <EmptyState
            title="Nenhum paciente encontrado"
            description="Ajuste os filtros de busca ou limpe o campo de pesquisa."
          />
        ) : (
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-5 py-3">Paciente</th>
                    <th className="px-5 py-3">Telefone</th>
                    <th className="px-5 py-3">Convênio</th>
                    <th className="px-5 py-3">Última visita</th>
                    <th className="px-5 py-3">Situação</th>
                    <th className="px-5 py-3 text-right">Ações</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 bg-white">
                  {filteredPatients.map((patient) => (
                    <tr key={patient.id} className="hover:bg-slate-50/70">
                      <td className="px-5 py-3.5">
                        <p className="font-semibold text-slate-900">{patient.fullName}</p>
                        <p className="text-xs text-slate-500">{patient.email || "Sem e-mail"}</p>
                      </td>
                      <td className="whitespace-nowrap px-5 py-3.5 text-slate-700">
                        {formatPhoneBR(patient.phoneE164)}
                      </td>
                      <td className="whitespace-nowrap px-5 py-3.5 text-slate-700">
                        {patient.insuranceName}
                      </td>
                      <td className="whitespace-nowrap px-5 py-3.5 text-slate-600">
                        {patient.lastVisitAt ? formatDateBR(patient.lastVisitAt) : "Sem registro"}
                      </td>
                      <td className="whitespace-nowrap px-5 py-3.5">
                        <StatusBadge
                          className={
                            patient.status === "ativo"
                              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                              : "border-slate-200 bg-slate-100 text-slate-600"
                          }
                        >
                          {patient.status === "ativo" ? "Ativo" : "Inativo"}
                        </StatusBadge>
                      </td>
                      <td className="whitespace-nowrap px-5 py-3.5 text-right">
                        <button
                          type="button"
                          onClick={() => setSelectedPatient(patient)}
                          className="text-xs font-semibold text-teal-700 hover:text-teal-800"
                        >
                          Ver detalhes
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        )
      ) : null}

      {selectedPatient ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Detalhes do paciente"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
        >
          <Card className="w-full max-w-lg p-6">
            <div className="flex items-start justify-between border-b border-slate-200 pb-3">
              <div>
                <h2 className="text-lg font-bold text-slate-900">{selectedPatient.fullName}</h2>
                <p className="text-xs text-slate-500">Ficha demonstrativa do paciente</p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedPatient(null)}
                aria-label="Fechar detalhes"
                className="rounded-lg p-1 text-slate-500 hover:bg-slate-100"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
            <dl className="mt-4 space-y-2.5 text-sm">
              <div className="flex justify-between gap-4">
                <dt className="text-slate-500">Telefone:</dt>
                <dd className="font-medium text-slate-900">
                  {formatPhoneBR(selectedPatient.phoneE164)}
                </dd>
              </div>
              <div className="flex justify-between gap-4">
                <dt className="text-slate-500">E-mail:</dt>
                <dd className="font-medium text-slate-900">
                  {selectedPatient.email || "Não informado"}
                </dd>
              </div>
              <div className="flex justify-between gap-4">
                <dt className="text-slate-500">Nascimento:</dt>
                <dd className="font-medium text-slate-900">
                  {formatDateBR(selectedPatient.birthDate)}
                </dd>
              </div>
              <div className="flex justify-between gap-4">
                <dt className="text-slate-500">Convênio:</dt>
                <dd className="font-medium text-slate-900">{selectedPatient.insuranceName}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Observações:</dt>
                <dd className="mt-1 rounded-lg bg-slate-50 p-3 text-slate-700">
                  {selectedPatient.notes || "Nenhuma observação registrada."}
                </dd>
              </div>
            </dl>
          </Card>
        </div>
      ) : null}
    </div>
  );
}
