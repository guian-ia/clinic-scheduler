import { buildApiUrl } from "@/lib/env";
import { ClientAppError } from "@/lib/errors";
import type { ProblemDetail, ValidationFieldError } from "@/types/auth";

const DEFAULT_TIMEOUT_MS = 15_000;

export interface ApiErrorOptions {
  status: number;
  code: string;
  detail: string;
  requestId?: string | null;
  errors?: ValidationFieldError[];
  isNetworkError?: boolean;
  isTimeout?: boolean;
}

export class ApiError extends ClientAppError {
  public readonly status: number;
  public readonly detail: string;
  public readonly requestId: string | null;
  public readonly errors: ValidationFieldError[];
  public readonly isNetworkError: boolean;
  public readonly isTimeout: boolean;

  public constructor(options: ApiErrorOptions) {
    super(options.detail, options.code, options.status);
    this.name = "ApiError";
    this.status = options.status;
    this.detail = options.detail;
    this.requestId = options.requestId ?? null;
    this.errors = options.errors ?? [];
    this.isNetworkError = options.isNetworkError ?? false;
    this.isTimeout = options.isTimeout ?? false;
  }

  public get isServiceUnavailable(): boolean {
    return this.status === 503 || this.isNetworkError || this.isTimeout;
  }
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  headers?: Record<string, string>;
  requiresAuth?: boolean;
  includeCredentials?: boolean;
  csrfHeader?: boolean;
  retryOnUnauthorized?: boolean;
  timeoutMs?: number;
  signal?: AbortSignal;
  requestId?: string;
}

export interface ApiClientConfig {
  getAccessToken: () => string | null;
  onRefreshSession: () => Promise<string | null>;
  onSessionExpired?: () => void;
}

function generateRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseValidationErrors(raw: unknown): ValidationFieldError[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const parsed: ValidationFieldError[] = [];
  for (const item of raw) {
    if (!isRecord(item)) {
      continue;
    }
    const field = typeof item.field === "string" ? item.field : "";
    const message = typeof item.message === "string" ? item.message : "";
    const errorType = typeof item.error_type === "string" ? item.error_type : "";
    if (field || message) {
      parsed.push({ field, message, error_type: errorType });
    }
  }
  return parsed;
}

const RAW_ENGLISH_HTTP_DETAILS = new Set([
  "not found",
  "internal server error",
  "method not allowed",
  "bad gateway",
  "service unavailable",
  "gateway timeout",
  "unauthorized",
  "forbidden",
  "unprocessable entity",
  "unprocessable content",
  "too many requests",
  "bad request",
]);

function defaultMessageForStatus(status: number, code?: string): string {
  if (status === 401 && (code === "authentication_failed" || code === "invalid_credentials")) {
    return "E-mail ou senha inválidos.";
  }
  if (status >= 500) {
    return "Não foi possível conectar ao servidor. Tente novamente.";
  }
  switch (status) {
    case 401:
      return "Sua sessão expirou ou as credenciais são inválidas.";
    case 403:
      return "Você não tem permissão para realizar esta operação.";
    case 404:
      return "Recurso não encontrado.";
    case 422:
      return "Verifique os dados informados.";
    case 429:
      return "Muitas tentativas. Aguarde alguns minutos.";
    default:
      return "Não foi possível concluir a requisição. Tente novamente em instantes.";
  }
}

function resolveFriendlyDetail(status: number, code: string, rawDetail: unknown): string {
  if (status === 401 && (code === "authentication_failed" || code === "invalid_credentials")) {
    return "E-mail ou senha inválidos.";
  }
  if (status === 404 || status >= 500) {
    return defaultMessageForStatus(status, code);
  }
  if (typeof rawDetail === "string") {
    const trimmed = rawDetail.trim();
    if (trimmed.length > 0 && !RAW_ENGLISH_HTTP_DETAILS.has(trimmed.toLowerCase())) {
      return trimmed;
    }
  }
  return defaultMessageForStatus(status, code);
}

export async function parseProblemDetail(response: Response): Promise<ProblemDetail> {
  const fallback: ProblemDetail = {
    type: "about:blank",
    title: response.statusText || "Erro na requisição",
    status: response.status,
    detail: defaultMessageForStatus(response.status),
    code: `http_${response.status}`,
    request_id: response.headers.get("x-request-id"),
    errors: [],
  };

  let rawText = "";
  try {
    rawText = await response.text();
  } catch {
    return fallback;
  }

  if (!rawText.trim()) {
    return fallback;
  }

  let parsedJson: unknown;
  try {
    parsedJson = JSON.parse(rawText);
  } catch {
    return fallback;
  }

  if (!isRecord(parsedJson)) {
    return fallback;
  }

  const resolvedStatus = typeof parsedJson.status === "number" ? parsedJson.status : response.status;
  const resolvedCode =
    typeof parsedJson.code === "string" && parsedJson.code.trim().length > 0
      ? parsedJson.code
      : fallback.code;

  return {
    type: typeof parsedJson.type === "string" ? parsedJson.type : fallback.type,
    title: typeof parsedJson.title === "string" ? parsedJson.title : fallback.title,
    status: resolvedStatus,
    detail: resolveFriendlyDetail(resolvedStatus, resolvedCode, parsedJson.detail),
    code: resolvedCode,
    request_id:
      typeof parsedJson.request_id === "string"
        ? parsedJson.request_id
        : fallback.request_id,
    errors: parseValidationErrors(parsedJson.errors),
  };
}

export class ApiClient {
  private readonly config: ApiClientConfig;

  public constructor(config: ApiClientConfig) {
    this.config = config;
  }

  public async request<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
    return this.execute<T>(path, options, false);
  }

  private async execute<T>(
    path: string,
    options: ApiRequestOptions,
    hasRetried: boolean,
  ): Promise<T> {
    const {
      method = "GET",
      body,
      headers = {},
      requiresAuth = true,
      includeCredentials = false,
      csrfHeader = false,
      retryOnUnauthorized = true,
      timeoutMs = DEFAULT_TIMEOUT_MS,
      signal,
      requestId = generateRequestId(),
    } = options;

    const requestHeaders = new Headers(headers);
    requestHeaders.set("Accept", "application/json, application/problem+json");
    requestHeaders.set("X-Request-ID", requestId);

    if (body !== undefined && !requestHeaders.has("Content-Type")) {
      requestHeaders.set("Content-Type", "application/json");
    }

    if (csrfHeader) {
      requestHeaders.set("X-Requested-With", "XMLHttpRequest");
    }

    if (requiresAuth) {
      const token = this.config.getAccessToken();
      if (token) {
        requestHeaders.set("Authorization", `Bearer ${token}`);
      }
    }

    const controller = new AbortController();
    let timedOut = false;
    const timeoutId = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);

    const onExternalAbort = () => {
      controller.abort();
    };
    if (signal) {
      if (signal.aborted) {
        clearTimeout(timeoutId);
        throw new ApiError({
          status: 0,
          code: "request_aborted",
          detail: "Requisição cancelada.",
          requestId,
          isNetworkError: true,
        });
      }
      signal.addEventListener("abort", onExternalAbort, { once: true });
    }

    let response: Response;
    try {
      response = await fetch(buildApiUrl(path), {
        method,
        headers: requestHeaders,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        credentials: includeCredentials ? "include" : "same-origin",
        signal: controller.signal,
      });
    } catch (error) {
      clearTimeout(timeoutId);
      if (signal) {
        signal.removeEventListener("abort", onExternalAbort);
      }

      if (timedOut) {
        throw new ApiError({
          status: 503,
          code: "request_timeout",
          detail: "Não foi possível conectar ao servidor. Tente novamente.",
          requestId,
          isTimeout: true,
        });
      }

      if (signal?.aborted || (error instanceof DOMException && error.name === "AbortError")) {
        throw new ApiError({
          status: 0,
          code: "request_aborted",
          detail: "Requisição cancelada.",
          requestId,
          isNetworkError: true,
        });
      }

      throw new ApiError({
        status: 503,
        code: "network_unavailable",
        detail: "Não foi possível conectar ao servidor. Tente novamente.",
        requestId,
        isNetworkError: true,
      });
    } finally {
      clearTimeout(timeoutId);
      if (signal) {
        signal.removeEventListener("abort", onExternalAbort);
      }
    }

    if (response.status === 401 && retryOnUnauthorized && !hasRetried) {
      const nextToken = await this.config.onRefreshSession();
      if (nextToken) {
        return this.execute<T>(path, options, true);
      }
      this.config.onSessionExpired?.();
    }

    if (!response.ok) {
      const problem = await parseProblemDetail(response);
      throw new ApiError({
        status: problem.status,
        code: problem.code,
        detail: problem.detail,
        requestId: problem.request_id ?? requestId,
        errors: problem.errors,
      });
    }

    if (response.status === 204) {
      return undefined as T;
    }

    const text = await response.text();
    if (!text.trim()) {
      return undefined as T;
    }
    return JSON.parse(text) as T;
  }
}
