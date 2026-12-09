import { ApiClient, ApiError } from "@/lib/apiClient";
import { AuthTabSync, withCrossTabRefreshLock } from "@/lib/authBroadcast";
import type {
  AccessTokenResponse,
  AuthStatus,
  LoginRequest,
  MeResponse,
} from "@/types/auth";

export interface SessionSnapshot {
  status: AuthStatus;
  user: MeResponse | null;
  errorMessage: string | null;
  noticeMessage: string | null;
}

type SessionListener = (snapshot: SessionSnapshot) => void;

export class SessionController {
  private accessToken: string | null = null;
  private refreshPromise: Promise<string | null> | null = null;
  private tabSync: AuthTabSync | null = null;
  private unsubscribeSync: (() => void) | null = null;
  private active = false;
  private listeners = new Set<SessionListener>();

  private snapshot: SessionSnapshot = {
    status: "initializing",
    user: null,
    errorMessage: null,
    noticeMessage: null,
  };

  public readonly apiClient: ApiClient;

  public constructor() {
    this.apiClient = new ApiClient({
      getAccessToken: () => this.accessToken,
      onRefreshSession: () =>
        this.performRefresh({ publishEvent: true, updateStatus: true }),
      onSessionExpired: () => {
        this.clearSession(
          "unauthenticated",
          "Sua sessão expirou. Faça login novamente para continuar.",
        );
        this.tabSync?.publish("SESSION_EXPIRED");
      },
    });
  }

  public getSnapshot(): SessionSnapshot {
    return this.snapshot;
  }

  public subscribe(listener: SessionListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  public start(): void {
    this.active = true;
    const sync = new AuthTabSync();
    this.tabSync = sync;
    this.unsubscribeSync = sync.subscribe((event) => {
      if (event.type === "LOGOUT") {
        this.clearSession("unauthenticated");
        return;
      }
      if (event.type === "SESSION_EXPIRED") {
        this.clearSession("unauthenticated", "Sua sessão foi encerrada em outra aba.");
        return;
      }
      if (event.type === "SESSION_REFRESHED") {
        void this.bootstrap();
      }
    });
    void this.bootstrap();
  }

  public stop(): void {
    this.active = false;
    this.unsubscribeSync?.();
    this.unsubscribeSync = null;
    this.tabSync?.close();
    this.tabSync = null;
  }

  public clearNotice(): void {
    this.updateSnapshot({ ...this.snapshot, noticeMessage: null });
  }

  public async retrySession(): Promise<void> {
    this.updateSnapshot({
      ...this.snapshot,
      status: "initializing",
      errorMessage: null,
    });
    await this.bootstrap();
  }

  public async login(credentials: LoginRequest): Promise<void> {
    this.updateSnapshot({
      ...this.snapshot,
      errorMessage: null,
      noticeMessage: null,
    });

    const tokenResponse = await this.apiClient.request<AccessTokenResponse>(
      "/api/v1/auth/login",
      {
        method: "POST",
        body: credentials,
        requiresAuth: false,
        includeCredentials: true,
        retryOnUnauthorized: false,
      },
    );

    this.accessToken = tokenResponse.access_token;

    try {
      const profile = await this.fetchCurrentUser();
      this.updateSnapshot({
        status: "authenticated",
        user: profile,
        errorMessage: null,
        noticeMessage: null,
      });
      this.tabSync?.publish("SESSION_REFRESHED");
    } catch (error) {
      this.accessToken = null;
      throw error;
    }
  }

  public async logout(): Promise<void> {
    let remoteNotice: string | null = null;
    try {
      await this.apiClient.request<void>("/api/v1/auth/logout", {
        method: "POST",
        requiresAuth: false,
        includeCredentials: true,
        csrfHeader: true,
        retryOnUnauthorized: false,
      });
    } catch {
      remoteNotice =
        "Sessão encerrada neste navegador, mas não foi possível confirmar a revogação remota no servidor.";
    } finally {
      this.clearSession("unauthenticated", remoteNotice);
      this.tabSync?.publish("LOGOUT");
    }
  }

  private async bootstrap(): Promise<void> {
    try {
      const token = await this.performRefresh({
        publishEvent: false,
        updateStatus: false,
      });

      if (!token) {
        this.clearSession("unauthenticated");
        return;
      }

      const profile = await this.fetchCurrentUser();
      this.updateSnapshot({
        status: "authenticated",
        user: profile,
        errorMessage: null,
        noticeMessage: null,
      });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        this.clearSession("unauthenticated");
        return;
      }
      const message =
        error instanceof ApiError
          ? error.detail
          : "Não foi possível validar sua sessão no momento. Tente novamente.";
      this.updateSnapshot({
        ...this.snapshot,
        status: "error",
        errorMessage: message,
      });
    }
  }

  private async fetchCurrentUser(): Promise<MeResponse> {
    return this.apiClient.request<MeResponse>("/api/v1/auth/me", {
      method: "GET",
      requiresAuth: true,
      retryOnUnauthorized: true,
    });
  }

  private performRefresh(options: {
    publishEvent: boolean;
    updateStatus: boolean;
  }): Promise<string | null> {
    if (this.refreshPromise) {
      return this.refreshPromise;
    }

    const promise = withCrossTabRefreshLock(async () => {
      if (options.updateStatus && this.snapshot.status !== "initializing") {
        this.updateSnapshot({ ...this.snapshot, status: "refreshing" });
      }

      const unauthenticatedClient = new ApiClient({
        getAccessToken: () => null,
        onRefreshSession: async () => null,
      });

      try {
        const tokenResponse = await this.executeRefreshRequest(unauthenticatedClient);
        this.accessToken = tokenResponse.access_token;

        if (options.updateStatus && this.snapshot.status === "refreshing") {
          this.updateSnapshot({ ...this.snapshot, status: "authenticated" });
        }
        if (options.publishEvent) {
          this.tabSync?.publish("SESSION_REFRESHED");
        }
        return tokenResponse.access_token;
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          this.accessToken = null;
          return null;
        }
        if (options.updateStatus && this.snapshot.status === "refreshing") {
          this.updateSnapshot({ ...this.snapshot, status: "authenticated" });
        }
        throw error;
      }
    }).finally(() => {
      this.refreshPromise = null;
    });

    this.refreshPromise = promise;
    return promise;
  }

  private async executeRefreshRequest(
    unauthenticatedClient: ApiClient,
  ): Promise<AccessTokenResponse> {
    const maxGraceRetries = 3;
    for (let attempt = 0; attempt <= maxGraceRetries; attempt += 1) {
      try {
        return await unauthenticatedClient.request<AccessTokenResponse>(
          "/api/v1/auth/refresh",
          {
            method: "POST",
            requiresAuth: false,
            includeCredentials: true,
            csrfHeader: true,
            retryOnUnauthorized: false,
          },
        );
      } catch (error) {
        const isGraceConflict =
          error instanceof ApiError &&
          error.status === 401 &&
          error.code === "refresh_in_progress";
        if (!isGraceConflict) {
          throw error;
        }
        if (attempt === maxGraceRetries) {
          throw new ApiError({
            status: 503,
            code: "refresh_in_progress",
            detail: "Renovação de sessão em andamento. Tente novamente em instantes.",
            requestId: error.requestId,
          });
        }
        await new Promise((resolve) => setTimeout(resolve, 200 * 2 ** attempt));
      }
    }
    throw new ApiError({
      status: 503,
      code: "refresh_in_progress",
      detail: "Renovação de sessão em andamento. Tente novamente em instantes.",
    });
  }

  private clearSession(nextStatus: "unauthenticated" | "error", notice: string | null = null): void {
    this.accessToken = null;
    this.updateSnapshot({
      status: nextStatus,
      user: null,
      errorMessage: null,
      noticeMessage: notice,
    });
  }

  private updateSnapshot(next: SessionSnapshot): void {
    this.snapshot = next;
    if (!this.active) {
      return;
    }
    for (const listener of this.listeners) {
      listener(next);
    }
  }
}
