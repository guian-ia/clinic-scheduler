"use client";

import type { ReactNode } from "react";
import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BriefcaseMedical,
  CalendarDays,
  LayoutDashboard,
  Menu,
  Settings,
  Stethoscope,
  Users,
  X,
} from "lucide-react";

import { DEMO_ROLE_LABELS, cn } from "@/lib/formatters";
import type { DemoRole } from "@/types/clinic";

interface NavItem {
  href: string;
  label: string;
  icon: typeof LayoutDashboard;
}

const NAV_ITEMS: NavItem[] = [
  { href: "/", label: "Painel", icon: LayoutDashboard },
  { href: "/agenda", label: "Agenda", icon: CalendarDays },
  { href: "/pacientes", label: "Pacientes", icon: Users },
  { href: "/profissionais", label: "Profissionais", icon: Stethoscope },
  { href: "/servicos", label: "Serviços", icon: BriefcaseMedical },
  { href: "/configuracoes", label: "Configurações", icon: Settings },
];

export function AppShell({
  children,
  clinicName = "Clínica Saúde Plena",
  clinicSlug = "saude-plena",
}: {
  children: ReactNode;
  clinicName?: string;
  clinicSlug?: string;
}) {
  const pathname = usePathname();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [demoRole, setDemoRole] = useState<DemoRole>("clinic_admin");

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Drawer móvel */}
      {mobileMenuOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden" role="dialog" aria-modal="true" aria-label="Menu de navegação">
          <div
            className="fixed inset-0 bg-slate-900/40"
            onClick={() => setMobileMenuOpen(false)}
          />
          <aside className="relative z-50 flex w-72 flex-col border-r border-slate-200 bg-white">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <div>
                <p className="text-sm font-bold text-teal-800">{clinicName}</p>
                <p className="text-xs text-slate-500">/{clinicSlug} · America/Sao_Paulo</p>
              </div>
              <button
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                aria-label="Fechar menu"
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
            <nav aria-label="Navegação principal" className="flex-1 space-y-1 px-3 py-4">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const active = pathname === item.href;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={() => setMobileMenuOpen(false)}
                    className={cn(
                      "flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition",
                      active
                        ? "bg-teal-50 text-teal-800"
                        : "text-slate-600 hover:bg-slate-100 hover:text-slate-900",
                    )}
                  >
                    <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{item.label}</span>
                  </Link>
                );
              })}
            </nav>
          </aside>
        </div>
      ) : null}

      <div className="flex min-h-screen">
        {/* Sidebar fixa em desktop */}
        <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-200 bg-white lg:flex">
          <div className="border-b border-slate-200 px-5 py-5">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-teal-700 text-sm font-bold text-white">
                SP
              </div>
              <div className="min-w-0">
                <p className="truncate text-sm font-bold text-slate-900">{clinicName}</p>
                <p className="truncate text-xs text-slate-500">/{clinicSlug}</p>
              </div>
            </div>
          </div>

          <nav aria-label="Menu lateral" className="flex-1 space-y-1 px-3 py-4">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = pathname === item.href;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={cn(
                    "flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition",
                    active
                      ? "bg-teal-50 text-teal-800"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900",
                  )}
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </nav>

          <div className="border-t border-slate-200 p-4">
            <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
              <p className="font-semibold text-slate-800">Prévia 1.0 (Simulada)</p>
              <p className="mt-1">
                Dados demonstrativos em memória. Sem persistência no banco de produção.
              </p>
            </div>
          </div>
        </aside>

        {/* Área principal */}
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-xs">
            <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => setMobileMenuOpen(true)}
                  aria-label="Abrir menu"
                  className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
                >
                  <Menu className="h-5 w-5" aria-hidden="true" />
                </button>
                <div>
                  <p className="text-sm font-semibold text-slate-900 lg:hidden">
                    {clinicName}
                  </p>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-800">
                      Modo Demonstração (Dados Simulados)
                    </span>
                    <span className="hidden text-xs text-slate-500 sm:inline">
                      Fuso: America/Sao_Paulo (DD/MM/AAAA · HH:mm)
                    </span>
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-2">
                <label htmlFor="demo-role-select" className="text-xs font-medium text-slate-600">
                  Perfil visual:
                </label>
                <select
                  id="demo-role-select"
                  value={demoRole}
                  onChange={(event) => setDemoRole(event.target.value as DemoRole)}
                  className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 focus:border-teal-600 focus:outline-none"
                >
                  {(Object.keys(DEMO_ROLE_LABELS) as DemoRole[]).map((roleKey) => (
                    <option key={roleKey} value={roleKey}>
                      {DEMO_ROLE_LABELS[roleKey]}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </header>

          <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6">
            {children}
          </main>
        </div>
      </div>
    </div>
  );
}
