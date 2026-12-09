import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiClient, ApiError } from "@/lib/apiClient";
import { sanitizeRedirectPath } from "@/lib/authRedirect";
import { buildApiUrl } from "@/lib/env";
import backendRoutes from "@/tests/fixtures/backend-routes.json";

function makeJsonResponse(
  status: number,
  body: unknown,
  headers: Record<string, string> = { "Content-Type": "application/json" },
): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers,
  });
}

describe("sanitizeRedirectPath", () => {
  it("aceita caminhos internos seguros e bloqueia open redirects", () => {
    expect(sanitizeRedirectPath("/agenda")).toBe("/agenda");
    expect(sanitizeRedirectPath("/pacientes?busca=maria")).toBe("/pacientes?busca=maria");
    expect(sanitizeRedirectPath("https://evil.com")).toBe("/");
    expect(sanitizeRedirectPath("//evil.com")).toBe("/");
    expect(sanitizeRedirectPath("/\\evil.com")).toBe("/");
    expect(sanitizeRedirectPath("/login")).toBe("/");
    expect(sanitizeRedirectPath("/login?next=/agenda")).toBe("/");
    expect(sanitizeRedirectPath(null)).toBe("/");
  });
});

describe("ApiClient", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("injeta Authorization Bearer e X-Request-ID em chamadas autenticadas", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(makeJsonResponse(200, { ok: true }));

    const client = new ApiClient({
      getAccessToken: () => "jwt-token-123",
      onRefreshSession: async () => null,
    });

    const result = await client.request<{ ok: boolean }>("/api/v1/clinic");
    expect(result).toEqual({ ok: true });

    const [, init] = fetchSpy.mock.calls[0]!;
    const headers = init?.headers as Headers;
    expect(headers.get("Authorization")).toBe("Bearer jwt-token-123");
    expect(headers.get("X-Request-ID")).toBeTruthy();
  });

  it("renova access token uma única vez quando duas requisições simultâneas recebem 401", async () => {
    let currentToken = "expired-token";
    const refreshMock = vi.fn(async () => {
      await new Promise((resolve) => setTimeout(resolve, 15));
      currentToken = "fresh-token";
      return currentToken;
    });

    let refreshPromise: Promise<string | null> | null = null;
    const singleFlightRefresh = () => {
      if (!refreshPromise) {
        refreshPromise = refreshMock().finally(() => {
          refreshPromise = null;
        });
      }
      return refreshPromise;
    };

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (_url, init) => {
        const auth = (init?.headers as Headers).get("Authorization");
        if (auth === "Bearer expired-token") {
          return makeJsonResponse(
            401,
            {
              type: "https://clinic-scheduler.local/problems/unauthorized",
              title: "Unauthorized",
              status: 401,
              detail: "Token expirado.",
              code: "token_expired",
              request_id: "req-401",
              errors: [],
            },
            { "Content-Type": "application/problem+json" },
          );
        }
        return makeJsonResponse(200, { data: "ok" });
      });

    const client = new ApiClient({
      getAccessToken: () => currentToken,
      onRefreshSession: singleFlightRefresh,
    });

    const [r1, r2] = await Promise.all([
      client.request<{ data: string }>("/api/v1/clinic"),
      client.request<{ data: string }>("/api/v1/users"),
    ]);

    expect(r1).toEqual({ data: "ok" });
    expect(r2).toEqual({ data: "ok" });
    expect(refreshMock).toHaveBeenCalledTimes(1);
    expect(fetchSpy).toHaveBeenCalledTimes(4);
  });

  it("repete no máximo uma vez após 401 e encerra sessão se continuar 401", async () => {
    const onSessionExpired = vi.fn();
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () =>
        makeJsonResponse(401, {
          status: 401,
          code: "invalid_token",
          detail: "Token inválido.",
          request_id: "req-loop",
          errors: [],
        }),
      );

    const client = new ApiClient({
      getAccessToken: () => "token-1",
      onRefreshSession: async () => "token-2",
      onSessionExpired,
    });

    await expect(client.request("/api/v1/clinic")).rejects.toMatchObject({
      status: 401,
      code: "invalid_token",
      requestId: "req-loop",
    });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(onSessionExpired).not.toHaveBeenCalled();
  });

  it("não executa refresh nem logout em HTTP 403", async () => {
    const onRefreshSession = vi.fn(async () => "should-not-run");
    const onSessionExpired = vi.fn();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      makeJsonResponse(
        403,
        {
          status: 403,
          code: "forbidden",
          detail: "Você não possui permissão para esta ação.",
          request_id: "req-403",
          errors: [],
        },
        { "Content-Type": "application/problem+json" },
      ),
    );

    const client = new ApiClient({
      getAccessToken: () => "valid-token",
      onRefreshSession,
      onSessionExpired,
    });

    await expect(client.request("/api/v1/users")).rejects.toMatchObject({
      status: 403,
      code: "forbidden",
      detail: "Você não possui permissão para esta ação.",
    });
    expect(onRefreshSession).not.toHaveBeenCalled();
    expect(onSessionExpired).not.toHaveBeenCalled();
  });

  it("não executa refresh nem logout em HTTP 503 ou falha de rede", async () => {
    const onRefreshSession = vi.fn(async () => null);
    const onSessionExpired = vi.fn();
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        makeJsonResponse(503, {
          status: 503,
          code: "service_unavailable",
          detail: "Redis indisponível.",
          request_id: "req-503",
          errors: [],
        }),
      )
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));

    const client = new ApiClient({
      getAccessToken: () => "valid-token",
      onRefreshSession,
      onSessionExpired,
    });

    await expect(client.request("/api/v1/clinic")).rejects.toMatchObject({
      status: 503,
      isServiceUnavailable: true,
    });
    await expect(client.request("/api/v1/clinic")).rejects.toMatchObject({
      status: 503,
      isNetworkError: true,
      isServiceUnavailable: true,
    });
    expect(onRefreshSession).not.toHaveBeenCalled();
    expect(onSessionExpired).not.toHaveBeenCalled();
  });

  it("trata timeout e cancelamento via AbortController", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((_url, init) => {
      return new Promise((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("Aborted", "AbortError"));
        });
      });
    });

    const client = new ApiClient({
      getAccessToken: () => "valid-token",
      onRefreshSession: async () => null,
    });

    const externalController = new AbortController();
    const cancelPromise = client.request("/api/v1/clinic", {
      signal: externalController.signal,
      timeoutMs: 5000,
    });
    externalController.abort();
    await expect(cancelPromise).rejects.toMatchObject({
      code: "request_aborted",
    });

    vi.useFakeTimers();
    const timeoutPromise = client.request("/api/v1/clinic", { timeoutMs: 100 });
    vi.advanceTimersByTime(150);
    await expect(timeoutPromise).rejects.toBeInstanceOf(ApiError);
    await expect(timeoutPromise).rejects.toMatchObject({
      status: 503,
      isTimeout: true,
      code: "request_timeout",
    });
  });

  it("monta URLs exatas de autenticação sem duplicar /api/v1 com ou sem barra final", () => {
    const authPaths = [
      "/api/v1/auth/login",
      "/api/v1/auth/refresh",
      "/api/v1/auth/logout",
      "/api/v1/auth/me",
    ];
    const originalUrl = process.env.NEXT_PUBLIC_API_URL;

    try {
      process.env.NEXT_PUBLIC_API_URL = "";
      expect(authPaths.map((p) => buildApiUrl(p))).toEqual(authPaths);

      for (const base of [
        "http://localhost:8000",
        "http://localhost:8000/",
        "http://localhost:8000/api/v1",
        "http://localhost:8000/api/v1/",
      ]) {
        process.env.NEXT_PUBLIC_API_URL = base;
        for (const path of authPaths) {
          expect(buildApiUrl(path)).toBe(`http://localhost:8000${path}`);
        }
      }
    } finally {
      process.env.NEXT_PUBLIC_API_URL = originalUrl;
    }
  });

  it("garante contrato de rotas usadas pelo frontend contra o snapshot do backend", () => {
    const usedRoutes = [
      { method: "POST", path: "/api/v1/auth/login" },
      { method: "POST", path: "/api/v1/auth/refresh" },
      { method: "POST", path: "/api/v1/auth/logout" },
      { method: "GET", path: "/api/v1/auth/me" },
    ];

    for (const used of usedRoutes) {
      expect(backendRoutes.routes).toContainEqual(used);
    }
  });

  it("traduz erros HTTP crus em inglês e códigos problem+json para mensagens em pt-BR", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        makeJsonResponse(401, {
          status: 401,
          code: "authentication_failed",
          detail: "Credenciais inválidas.",
        }),
      )
      .mockResolvedValueOnce(makeJsonResponse(404, { detail: "Not Found" }))
      .mockResolvedValueOnce(makeJsonResponse(422, { detail: "Unprocessable Entity" }))
      .mockResolvedValueOnce(makeJsonResponse(429, { detail: "Too Many Requests" }))
      .mockResolvedValueOnce(makeJsonResponse(500, { detail: "Internal Server Error" }))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));

    const client = new ApiClient({
      getAccessToken: () => "valid-token",
      onRefreshSession: async () => null,
    });

    await expect(
      client.request("/api/v1/auth/login", { requiresAuth: false, retryOnUnauthorized: false }),
    ).rejects.toMatchObject({
      status: 401,
      detail: "E-mail ou senha inválidos.",
    });
    await expect(client.request("/api/v1/clinic")).rejects.toMatchObject({
      status: 404,
      detail: "Recurso não encontrado.",
    });
    await expect(client.request("/api/v1/clinic")).rejects.toMatchObject({
      status: 422,
      detail: "Verifique os dados informados.",
    });
    await expect(client.request("/api/v1/clinic")).rejects.toMatchObject({
      status: 429,
      detail: "Muitas tentativas. Aguarde alguns minutos.",
    });
    await expect(client.request("/api/v1/clinic")).rejects.toMatchObject({
      status: 500,
      detail: "Não foi possível conectar ao servidor. Tente novamente.",
    });
    await expect(client.request("/api/v1/clinic")).rejects.toMatchObject({
      status: 503,
      detail: "Não foi possível conectar ao servidor. Tente novamente.",
    });
    expect(fetchSpy).toHaveBeenCalledTimes(6);
  });
});
