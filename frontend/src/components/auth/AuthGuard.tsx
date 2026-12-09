"use client";

import { useEffect, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";

import { ErrorState, LoadingState } from "@/components/ui/Primitives";
import { useAuth } from "@/context/AuthContext";

export function AuthGuard({ children }: { children: ReactNode }) {
  const { status, errorMessage, retrySession } = useAuth();
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (status !== "unauthenticated") {
      return;
    }
    const search = typeof window !== "undefined" ? window.location.search : "";
    const target = `${pathname || "/"}${search}`;
    const nextParam = target && target !== "/" ? `?next=${encodeURIComponent(target)}` : "";
    router.replace(`/login${nextParam}`);
  }, [pathname, router, status]);

  if (status === "initializing") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <div className="w-full max-w-md">
          <LoadingState label="Validando sessão..." />
        </div>
      </div>
    );
  }

  if (status === "error") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <div className="w-full max-w-lg space-y-3">
          <ErrorState
            message={
              errorMessage ??
              "O servidor está temporariamente indisponível para validar sua sessão."
            }
            onRetry={() => {
              void retrySession();
            }}
          />
        </div>
      </div>
    );
  }

  if (status === "unauthenticated") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <div className="w-full max-w-md">
          <LoadingState label="Redirecionando para o login..." />
        </div>
      </div>
    );
  }

  return <>{children}</>;
}
