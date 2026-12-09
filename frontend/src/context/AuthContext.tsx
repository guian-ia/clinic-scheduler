"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import type { ApiClient } from "@/lib/apiClient";
import { SessionController } from "@/lib/sessionController";
import type { AuthStatus, LoginRequest, MeResponse } from "@/types/auth";

export interface AuthContextValue {
  status: AuthStatus;
  user: MeResponse | null;
  errorMessage: string | null;
  noticeMessage: string | null;
  apiClient: ApiClient;
  login: (credentials: LoginRequest) => Promise<void>;
  logout: () => Promise<void>;
  retrySession: () => Promise<void>;
  clearNotice: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [controller] = useState(() => new SessionController());
  const [snapshot, setSnapshot] = useState(() => controller.getSnapshot());

  useEffect(() => {
    const unsubscribe = controller.subscribe(setSnapshot);
    controller.start();
    return () => {
      unsubscribe();
      controller.stop();
    };
  }, [controller]);

  const login = useCallback(
    (credentials: LoginRequest) => controller.login(credentials),
    [controller],
  );
  const logout = useCallback(() => controller.logout(), [controller]);
  const retrySession = useCallback(() => controller.retrySession(), [controller]);
  const clearNotice = useCallback(() => controller.clearNotice(), [controller]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status: snapshot.status,
      user: snapshot.user,
      errorMessage: snapshot.errorMessage,
      noticeMessage: snapshot.noticeMessage,
      apiClient: controller.apiClient,
      login,
      logout,
      retrySession,
      clearNotice,
    }),
    [clearNotice, controller.apiClient, login, logout, retrySession, snapshot],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth deve ser utilizado dentro de AuthProvider.");
  }
  return ctx;
}
