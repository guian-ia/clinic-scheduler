import { Suspense } from "react";

import { LoadingState } from "@/components/ui/Primitives";
import { LoginView } from "@/features/auth/LoginView";

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
          <div className="w-full max-w-md">
            <LoadingState label="Carregando tela de acesso..." />
          </div>
        </div>
      }
    >
      <LoginView />
    </Suspense>
  );
}
