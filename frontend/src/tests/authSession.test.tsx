import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthGuard } from "@/components/auth/AuthGuard";
import { AppShell } from "@/components/layout/AppShell";
import { AuthProvider, useAuth } from "@/context/AuthContext";
import { LoginView } from "@/features/auth/LoginView";

const mockReplace = vi.fn();
let mockPathname = "/";
let mockSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace }),
  usePathname: () => mockPathname,
  useSearchParams: () => mockSearchParams,
}));

class MockBroadcastChannel {
  private static channels = new Map<string, Set<MockBroadcastChannel>>();
  public readonly name: string;
  private listeners = new Set<(event: MessageEvent<unknown>) => void>();

  public constructor(name: string) {
    this.name = name;
    const set = MockBroadcastChannel.channels.get(name) ?? new Set();
    set.add(this);
    MockBroadcastChannel.channels.set(name, set);
  }

  public postMessage(data: unknown): void {
    const peers = MockBroadcastChannel.channels.get(this.name);
    if (!peers) {
      return;
    }
    for (const peer of peers) {
      if (peer === this) {
        continue;
      }
      const event = new MessageEvent("message", { data });
      for (const listener of peer.listeners) {
        listener(event);
      }
    }
  }

  public addEventListener(
    type: string,
    listener: (event: MessageEvent<unknown>) => void,
  ): void {
    if (type === "message") {
      this.listeners.add(listener);
    }
  }

  public removeEventListener(
    type: string,
    listener: (event: MessageEvent<unknown>) => void,
  ): void {
    if (type === "message") {
      this.listeners.delete(listener);
    }
  }

  public close(): void {
    this.listeners.clear();
    MockBroadcastChannel.channels.get(this.name)?.delete(this);
  }

  public static resetAll(): void {
    MockBroadcastChannel.channels.clear();
  }
}

const SAMPLE_ME = {
  user_id: "11111111-1111-1111-1111-111111111111",
  email: "admin@saudeplena.dev",
  full_name: "Dra. Camila Ferreira",
  role: "clinic_admin" as const,
  clinic_id: "22222222-2222-2222-2222-222222222222",
  clinic_status: "active",
  professional_id: null,
  permissions: { "clinic.settings.manage": true },
};

function makeJsonResponse(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function SessionProbe() {
  const { status, user, noticeMessage, logout, apiClient } = useAuth();
  return (
    <div>
      <span data-testid="auth-status">{status}</span>
      <span data-testid="auth-user">{user?.full_name ?? "anonimo"}</span>
      <span data-testid="auth-notice">{noticeMessage ?? ""}</span>
      <button
        type="button"
        onClick={() => {
          void logout();
        }}
      >
        Encerrar sessão
      </button>
      <button
        type="button"
        onClick={() => {
          void apiClient.request("/api/v1/clinic").catch(() => undefined);
        }}
      >
        Chamar API
      </button>
    </div>
  );
}

describe("AuthProvider, AuthGuard e LoginView", () => {
  beforeEach(() => {
    mockReplace.mockReset();
    mockPathname = "/";
    mockSearchParams = new URLSearchParams();
    localStorage.clear();
    sessionStorage.clear();
    MockBroadcastChannel.resetAll();
    vi.stubGlobal("BroadcastChannel", MockBroadcastChannel);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("bloqueia rota privada durante inicialização e recupera sessão após F5", async () => {
    let resolveRefresh!: (value: Response) => void;
    const refreshPending = new Promise<Response>((resolve) => {
      resolveRefresh = resolve;
    });

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (url) => {
        const target = String(url);
        if (target.endsWith("/api/v1/auth/refresh")) {
          return refreshPending;
        }
        if (target.endsWith("/api/v1/auth/me")) {
          return makeJsonResponse(200, SAMPLE_ME);
        }
        return makeJsonResponse(404, {});
      });

    render(
      <AuthProvider>
        <AuthGuard>
          <div>Conteúdo Clínico Privado</div>
        </AuthGuard>
      </AuthProvider>,
    );

    expect(screen.getByText("Validando sessão...")).toBeInTheDocument();
    expect(screen.queryByText("Conteúdo Clínico Privado")).not.toBeInTheDocument();

    resolveRefresh(
      makeJsonResponse(200, {
        access_token: "mem-access-token",
        token_type: "bearer",
        expires_in: 900,
      }),
    );

    await waitFor(() => {
      expect(screen.getByText("Conteúdo Clínico Privado")).toBeInTheDocument();
    });

    const refreshInit = fetchSpy.mock.calls[0]?.[1];
    const refreshHeaders = refreshInit?.headers as Headers;
    expect(refreshInit?.credentials).toBe("include");
    expect(refreshHeaders.get("X-Requested-With")).toBe("XMLHttpRequest");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("redireciona para /login quando refresh no F5 retorna 401", async () => {
    mockPathname = "/agenda";
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      makeJsonResponse(401, { status: 401, code: "refresh_expired", detail: "Expirado" }),
    );

    render(
      <AuthProvider>
        <AuthGuard>
          <div>Agenda Privada</div>
        </AuthGuard>
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith("/login?next=%2Fagenda");
    });
    expect(screen.queryByText("Agenda Privada")).not.toBeInTheDocument();
  });

  it("não declara sessão inválida quando boot recebe 503 e permite nova tentativa", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        makeJsonResponse(503, {
          status: 503,
          code: "redis_unavailable",
          detail: "Serviço temporariamente indisponível.",
        }),
      )
      .mockResolvedValueOnce(
        makeJsonResponse(200, {
          access_token: "recovered-token",
          token_type: "bearer",
          expires_in: 900,
        }),
      )
      .mockResolvedValueOnce(makeJsonResponse(200, SAMPLE_ME));

    render(
      <AuthProvider>
        <AuthGuard>
          <div>Conteúdo Recuperado</div>
        </AuthGuard>
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(
        screen.getByText("Não foi possível conectar ao servidor. Tente novamente."),
      ).toBeInTheDocument();
    });
    expect(mockReplace).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Tentar novamente" }));

    await waitFor(() => {
      expect(screen.getByText("Conteúdo Recuperado")).toBeInTheDocument();
    });
    expect(fetchSpy).toHaveBeenCalledTimes(3);
  });

  it("realiza login válido e trata login inválido sem persistir tokens", async () => {
    mockPathname = "/login";
    mockSearchParams = new URLSearchParams("next=/pacientes");

    vi.spyOn(globalThis, "fetch")
      // Boot refresh -> 401
      .mockResolvedValueOnce(makeJsonResponse(401, { status: 401, detail: "Sem sessão" }))
      // Primeiro login -> 401
      .mockResolvedValueOnce(
        makeJsonResponse(401, {
          status: 401,
          code: "invalid_credentials",
          detail: "E-mail ou senha inválidos.",
        }),
      )
      // Segundo login -> 200
      .mockResolvedValueOnce(
        makeJsonResponse(200, {
          access_token: "login-access-token",
          token_type: "bearer",
          expires_in: 900,
        }),
      )
      // /me -> 200
      .mockResolvedValueOnce(makeJsonResponse(200, SAMPLE_ME));

    render(
      <AuthProvider>
        <LoginView />
      </AuthProvider>,
    );

    fireEvent.change(screen.getByLabelText("E-mail"), {
      target: { value: "admin@saudeplena.dev" },
    });
    fireEvent.change(screen.getByLabelText("Senha"), {
      target: { value: "senha-errada" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Entrar" }));

    await waitFor(() => {
      expect(screen.getByText("E-mail ou senha inválidos.")).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("Senha"), {
      target: { value: "SenhaForte#2026" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Entrar" }));

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith("/pacientes");
    });

    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("executa logout com header CSRF e sincroniza encerramento entre abas sem vazar tokens", async () => {
    const postedMessages: unknown[] = [];
    const originalPost = MockBroadcastChannel.prototype.postMessage;
    vi.spyOn(MockBroadcastChannel.prototype, "postMessage").mockImplementation(function (
      this: MockBroadcastChannel,
      data: unknown,
    ) {
      postedMessages.push(data);
      originalPost.call(this, data);
    });

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (url) => {
        const target = String(url);
        if (target.endsWith("/api/v1/auth/refresh")) {
          return makeJsonResponse(200, {
            access_token: "tab-token",
            token_type: "bearer",
            expires_in: 900,
          });
        }
        if (target.endsWith("/api/v1/auth/me")) {
          return makeJsonResponse(200, SAMPLE_ME);
        }
        if (target.endsWith("/api/v1/auth/logout")) {
          return new Response(null, { status: 204 });
        }
        return makeJsonResponse(404, {});
      });

    // Aba 1 e Aba 2
    render(
      <>
        <AuthProvider>
          <SessionProbe />
        </AuthProvider>
        <AuthProvider>
          <SessionProbe />
        </AuthProvider>
      </>,
    );

    await waitFor(() => {
      const users = screen.getAllByTestId("auth-user");
      expect(users[0]).toHaveTextContent("Dra. Camila Ferreira");
      expect(users[1]).toHaveTextContent("Dra. Camila Ferreira");
    });

    fireEvent.click(screen.getAllByRole("button", { name: "Encerrar sessão" })[0]!);

    await waitFor(() => {
      const statuses = screen.getAllByTestId("auth-status");
      expect(statuses[0]).toHaveTextContent("unauthenticated");
      expect(statuses[1]).toHaveTextContent("unauthenticated");
    });

    const logoutCall = fetchSpy.mock.calls.find(([url]) =>
      String(url).endsWith("/api/v1/auth/logout"),
    );
    expect(logoutCall).toBeDefined();
    const logoutHeaders = logoutCall?.[1]?.headers as Headers;
    expect(logoutHeaders.get("X-Requested-With")).toBe("XMLHttpRequest");
    expect(logoutCall?.[1]?.credentials).toBe("include");

    expect(JSON.stringify(postedMessages)).not.toContain("tab-token");
    expect(postedMessages.some((msg) => (msg as { type?: string }).type === "LOGOUT")).toBe(
      true,
    );
  });

  it("coordena refresh concorrente entre abas usando Web Locks quando disponível", async () => {
    const lockRequestSpy = vi.fn(
      async (_name: string, callback: () => Promise<unknown>) => callback(),
    );
    vi.stubGlobal("navigator", {
      ...navigator,
      locks: { request: lockRequestSpy },
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith("/api/v1/auth/refresh")) {
        return makeJsonResponse(200, {
          access_token: "locked-token",
          token_type: "bearer",
          expires_in: 900,
        });
      }
      if (target.endsWith("/api/v1/auth/me")) {
        return makeJsonResponse(200, SAMPLE_ME);
      }
      return makeJsonResponse(200, {});
    });

    render(
      <>
        <AuthProvider>
          <SessionProbe />
        </AuthProvider>
        <AuthProvider>
          <SessionProbe />
        </AuthProvider>
      </>,
    );

    await waitFor(() => {
      const statuses = screen.getAllByTestId("auth-status");
      expect(statuses[0]).toHaveTextContent("authenticated");
      expect(statuses[1]).toHaveTextContent("authenticated");
    });

    expect(lockRequestSpy).toHaveBeenCalledWith(
      "clinic-auth-refresh",
      expect.any(Function),
    );
  });

  it("recupera de 401 refresh_in_progress sem Web Locks sem disparar logout", async () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      locks: undefined,
    });

    let refreshAttempts = 0;
    const postedMessages: unknown[] = [];
    const originalPost = MockBroadcastChannel.prototype.postMessage;
    vi.spyOn(MockBroadcastChannel.prototype, "postMessage").mockImplementation(function (
      this: MockBroadcastChannel,
      data: unknown,
    ) {
      postedMessages.push(data);
      originalPost.call(this, data);
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith("/api/v1/auth/refresh")) {
        refreshAttempts += 1;
        if (refreshAttempts === 1) {
          return makeJsonResponse(401, {
            status: 401,
            code: "refresh_in_progress",
            detail: "Rotação de token em andamento. Tente novamente.",
          });
        }
        return makeJsonResponse(200, {
          access_token: "recovered-after-grace",
          token_type: "bearer",
          expires_in: 900,
        });
      }
      if (target.endsWith("/api/v1/auth/me")) {
        return makeJsonResponse(200, SAMPLE_ME);
      }
      return makeJsonResponse(200, {});
    });

    render(
      <AuthProvider>
        <SessionProbe />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent("authenticated");
    });

    expect(refreshAttempts).toBe(2);
    expect(
      postedMessages.some((msg) => (msg as { type?: string }).type === "SESSION_EXPIRED"),
    ).toBe(false);
  });

  it("respeita limite máximo de retentativas em refresh_in_progress sem loop nem SESSION_EXPIRED", async () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      locks: undefined,
    });

    let refreshAttempts = 0;
    const postedMessages: unknown[] = [];
    const originalPost = MockBroadcastChannel.prototype.postMessage;
    vi.spyOn(MockBroadcastChannel.prototype, "postMessage").mockImplementation(function (
      this: MockBroadcastChannel,
      data: unknown,
    ) {
      postedMessages.push(data);
      originalPost.call(this, data);
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith("/api/v1/auth/refresh")) {
        refreshAttempts += 1;
        return makeJsonResponse(401, {
          status: 401,
          code: "refresh_in_progress",
          detail: "Rotação de token em andamento. Tente novamente.",
        });
      }
      return makeJsonResponse(200, {});
    });

    render(
      <AuthProvider>
        <SessionProbe />
      </AuthProvider>,
    );

    await waitFor(
      () => {
        expect(screen.getByTestId("auth-status")).toHaveTextContent("error");
      },
      { timeout: 4000 },
    );

    // 1 tentativa inicial + 3 retentativas limitadas = 4 chamadas no máximo
    expect(refreshAttempts).toBe(4);
    expect(
      postedMessages.some((msg) => (msg as { type?: string }).type === "SESSION_EXPIRED"),
    ).toBe(false);
  });

  it("encerra sessão imediatamente sem retentativas quando refresh está realmente expirado", async () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      locks: undefined,
    });

    let refreshAttempts = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith("/api/v1/auth/refresh")) {
        refreshAttempts += 1;
        return makeJsonResponse(401, {
          status: 401,
          code: "http_401",
          detail: "Refresh token inválido ou expirado.",
        });
      }
      return makeJsonResponse(200, {});
    });

    render(
      <AuthProvider>
        <SessionProbe />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent("unauthenticated");
    });

    expect(refreshAttempts).toBe(1);
  });

  it("exibe tela dedicada em pt-BR para super_admin sem clínica e permite Sair sem logout automático", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.endsWith("/api/v1/auth/refresh")) {
        return makeJsonResponse(200, {
          access_token: "super-admin-token",
          token_type: "bearer",
          expires_in: 900,
        });
      }
      if (target.endsWith("/api/v1/auth/me")) {
        return makeJsonResponse(200, {
          ...SAMPLE_ME,
          role: "super_admin",
          clinic_id: null,
          clinic_status: null,
        });
      }
      if (target.endsWith("/api/v1/auth/logout")) {
        return new Response(null, { status: 204 });
      }
      return makeJsonResponse(404, { detail: "Not Found" });
    });

    render(
      <AuthProvider>
        <AppShell>
          <div>Painel Clínico Restrito</div>
        </AppShell>
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(
        screen.getByText(
          "Esta conta é da plataforma e não pertence a uma clínica. As telas da clínica não estão disponíveis para este usuário.",
        ),
      ).toBeInTheDocument();
    });

    expect(screen.queryByText("Painel Clínico Restrito")).not.toBeInTheDocument();
    expect(
      fetchSpy.mock.calls.some(([url]) => String(url).endsWith("/api/v1/auth/logout")),
    ).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Sair" }));

    await waitFor(() => {
      expect(
        fetchSpy.mock.calls.some(([url]) => String(url).endsWith("/api/v1/auth/logout")),
      ).toBe(true);
    });
  });

  it("não exibe texto técnico cru 'Not Found' na interface de login em erro 404", async () => {
    mockPathname = "/login";
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(makeJsonResponse(401, { status: 401, detail: "Sem sessão" }))
      .mockResolvedValueOnce(makeJsonResponse(404, { detail: "Not Found" }));

    render(
      <AuthProvider>
        <LoginView />
      </AuthProvider>,
    );

    fireEvent.change(screen.getByLabelText("E-mail"), {
      target: { value: "admin@saudeplena.dev" },
    });
    fireEvent.change(screen.getByLabelText("Senha"), {
      target: { value: "SenhaForte#2026" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Entrar" }));

    await waitFor(() => {
      expect(screen.getByText("Recurso não encontrado.")).toBeInTheDocument();
    });
    expect(screen.queryByText("Not Found")).not.toBeInTheDocument();
  });
});
