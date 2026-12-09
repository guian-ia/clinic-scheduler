import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AgendaView } from "@/features/agenda/AgendaView";
import { DashboardView } from "@/features/dashboard/DashboardView";
import { PatientsView } from "@/features/patients/PatientsView";
import { ServicesView } from "@/features/services/ServicesView";
import { SettingsView } from "@/features/settings/SettingsView";

describe("Telas da Prévia 1.0 em pt-BR", () => {
  it("renderiza o Painel da Clínica com indicadores simulados", async () => {
    render(<DashboardView />);
    await waitFor(() => {
      expect(screen.getByText("Painel da Clínica")).toBeInTheDocument();
      expect(screen.getByText("Agendamentos do dia")).toBeInTheDocument();
      expect(screen.getByText("Próximos atendimentos do dia")).toBeInTheDocument();
    });
  });

  it("alterna visualizações Diária, Semanal e Mensal na Agenda", async () => {
    render(<AgendaView />);
    await waitFor(() => {
      expect(screen.getByText("Agenda Clínica")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Semanal" }));
    expect(screen.queryByText("Grade de horários (Prévia)")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mensal" }));
    expect(screen.getByText("Seg")).toBeInTheDocument();
  });

  it("valida cadastro demonstrativo de paciente sem persistência real", async () => {
    render(<PatientsView />);
    await waitFor(() => {
      expect(screen.getByText("Mariana Oliveira Santos")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Novo paciente/i }));
    fireEvent.click(screen.getByRole("button", { name: "Simular cadastro" }));
    expect(
      screen.getByText(/Informe o nome completo com pelo menos 3 caracteres/i),
    ).toBeInTheDocument();
  });

  it("exibe catálogo de serviços com valores em reais e configurações padrão", async () => {
    render(<ServicesView />);
    await waitFor(() => {
      expect(screen.getByText("Consulta Clínica Geral")).toBeInTheDocument();
    });

    render(<SettingsView />);
    await waitFor(() => {
      expect(screen.getByText("Configurações da Clínica")).toBeInTheDocument();
      expect(screen.getByDisplayValue("saude-plena")).toBeInTheDocument();
    });
  });
});
