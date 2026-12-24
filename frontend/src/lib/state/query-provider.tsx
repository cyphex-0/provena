"use client";

import { QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";

import { bootstrapSession, logoutAccount } from "@/lib/api/endpoints/auth";

import {
  authStore,
  hydrateFromStorage,
  initAuthSync,
  setAuthTransportHooks,
  subscribeSessionReset,
} from "./auth-store";
import { createQueryClient } from "./query-client";

export interface QueryProviderProps {
  children: ReactNode;
}

export function QueryProvider({ children }: QueryProviderProps) {
  const [queryClient] = useState(() => createQueryClient());

  useEffect(() => {
    setAuthTransportHooks({
      bootstrapAnonymous: async () => {
        const res = await bootstrapSession();
        authStore.getState().setSessionToken(res.session_token ?? null);
        authStore.getState().setSessionInfo({
          sessionId: res.session_id,
          userId: res.user_id ?? null,
          email: res.email ?? null,
          isAnonymous: res.is_anonymous,
        });
        return res.session_token ?? null;
      },
      logout: async () => {
        await logoutAccount();
      },
    });

    hydrateFromStorage();
    const cleanupSync = initAuthSync();

    // Cancel any in-flight requests from the previous session BEFORE clearing so
    // stale responses cannot resolve and repopulate the fresh cache.
    const cleanupReset = subscribeSessionReset(() => {
      void queryClient.cancelQueries();
      queryClient.clear();
    });

    return () => {
      cleanupReset();
      cleanupSync();
    };
  }, [queryClient]);

  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
