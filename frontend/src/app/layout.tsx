import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

import { AppShell } from "@/components/layout/AppShell";

export const metadata: Metadata = {
  title: "Clínica Saúde Plena · Gestão de Agendamentos",
  description:
    "Prévia 1.0 do painel administrativo e agenda clínica em português brasileiro.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return (
    <html lang="pt-BR">
      <body className="min-h-screen bg-slate-50 text-slate-900 antialiased">
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
