"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  createContext,
  use,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { toast } from "sonner";

import { bootstrapSession, getMe, type MeResponse } from "@/lib/api/endpoints/auth";
import { listWorkspaces, type WorkspaceSummary } from "@/lib/api/endpoints/workspaces";
import { isAbortError } from "@/lib/api/errors";
import {
  authStore,
  clearSession,
  subscribeSessionReset,
  useAuthStore,
  type AuthStatus,
} from "@/lib/state/auth-store";
import { queryKeys } from "@/lib/state/query-keys";
import { useUiStore } from "@/lib/state/ui-store";

import { buildHrefWithWorkspace, isConnectionError, isDocumentDetailRoute } from "./nav-items";

export type AuthModalTab = "register" | "login";

export interface WorkbenchShellState {
  workspaces: WorkspaceSummary[];
  activeWorkspace: WorkspaceSummary | null;
  activeWorkspaceId: string | null;
  activeConversationId: string | null;
  isWorkspacesLoading: boolean;
  isWorkspacesError: boolean;
  workspacesError: unknown;
  me: MeResponse | null;
  authStatus: AuthStatus;
  isAnonymous: boolean;
  requiresReLogin: boolean;
  sidebarCollapsed: boolean;
  mobileNavOpen: boolean;
  authModalOpen: boolean;
  authModalTab: AuthModalTab;
  isOffline: boolean;
  isColdStarting: boolean;
  coldStartElapsedSec: number;
  bootstrapError: unknown;
  isResettingSession: boolean;
}

export interface WorkbenchShellActions {
  selectWorkspace: (workspaceId: string) => void;
  handleWorkspaceDeleted: (deletedWorkspaceId: string) => void;
  selectConversation: (conversationId: string | null) => void;
  toggleSidebar: () => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setMobileNavOpen: (open: boolean) => void;
  openAuthModal: (tab?: AuthModalTab) => void;
  closeAuthModal: () => void;
  retryConnection: () => void;
  resetSession: () => Promise<void>;
  refetchWorkspaces: () => void;
}

export interface WorkbenchShellMeta {
  privacyNotices: string[];
  demoWorkspace: WorkspaceSummary | null;
  isDemoActive: boolean;
}

export interface WorkbenchShellContextValue {
  state: WorkbenchShellState;
  actions: WorkbenchShellActions;
  meta: WorkbenchShellMeta;
}

const WorkbenchShellContext = createContext<WorkbenchShellContextValue | null>(null);

let offlineEventOverride: boolean | null = null;
let offlineListenerCount = 0;

function subscribeOnlineStatus(callback: () => void): () => void {
  if (typeof window === "undefined") {
    return () => {};
  }
  offlineListenerCount += 1;
  const handleOnline = () => {
    offlineEventOverride = false;
    callback();
  };
  const handleOffline = () => {
    offlineEventOverride = true;
    callback();
  };
  window.addEventListener("online", handleOnline);
  window.addEventListener("offline", handleOffline);
  return () => {
    window.removeEventListener("online", handleOnline);
    window.removeEventListener("offline", handleOffline);
    offlineListenerCount = Math.max(0, offlineListenerCount - 1);
    if (offlineListenerCount === 0) {
      offlineEventOverride = null;
    }
  };
}

function getIsOfflineSnapshot(): boolean {
  if (offlineEventOverride !== null) {
    return offlineEventOverride;
  }
  return typeof navigator !== "undefined" && typeof navigator.onLine === "boolean"
    ? !navigator.onLine
    : false;
}

function getIsOfflineServerSnapshot(): boolean {
  return false;
}

export function useWorkbenchShell(): WorkbenchShellContextValue {
  const ctx = use(WorkbenchShellContext);
  if (!ctx) {
    throw new Error("useWorkbenchShell must be used inside WorkbenchShellProvider.");
  }
  return ctx;
}

export interface WorkbenchShellProviderProps {
  children: ReactNode;
  /** Threshold (ms) before an active initial bootstrap/workspace fetch displays the wake-up banner. */
  slowRequestThresholdMs?: number;
}

export function WorkbenchShellProvider({
  children,
  slowRequestThresholdMs = 4000,
}: WorkbenchShellProviderProps) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();

  const authStatus = useAuthStore((s) => s.status);
  const authUser = useAuthStore((s) => s.user);
  const requiresReLogin = useAuthStore((s) => s.requiresReLogin);
  const sessionVersion = useAuthStore((s) => s.sessionVersion);

  const storedWorkspaceId = useUiStore((s) => s.activeWorkspaceId);
  const activeConversationId = useUiStore((s) => s.activeConversationId);
  const sidebarCollapsed = useUiStore((s) => s.sidebarCollapsed);
  const setActiveWorkspaceId = useUiStore((s) => s.setActiveWorkspaceId);
  const setActiveConversationId = useUiStore((s) => s.setActiveConversationId);
  const toggleSidebar = useUiStore((s) => s.toggleSidebar);
  const setSidebarCollapsed = useUiStore((s) => s.setSidebarCollapsed);

  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authModalTab, setAuthModalTab] = useState<AuthModalTab>("register");
  const [isResettingSession, setIsResettingSession] = useState(false);
  const resettingRef = useRef(false);

  const browserIsOffline = useSyncExternalStore(
    subscribeOnlineStatus,
    getIsOfflineSnapshot,
    getIsOfflineServerSnapshot,
  );
  const [manualOnlineOverride, setManualOnlineOverride] = useState(false);
  const isOffline = browserIsOffline && !manualOnlineOverride;
  const [slowWaitState, setSlowWaitState] = useState<{ isSlow: boolean; elapsedSec: number }>({
    isSlow: false,
    elapsedSec: 0,
  });
  const waitStartedAtRef = useRef<number | null>(null);

  useEffect(() => {
    if (!browserIsOffline) {
      const id = window.setTimeout(() => setManualOnlineOverride(false), 0);
      return () => window.clearTimeout(id);
    }
    return undefined;
  }, [browserIsOffline]);

  // Keep UI selections strictly tied to the active session across tabs and resets.
  useEffect(() => {
    return subscribeSessionReset(() => {
      useUiStore.getState().resetUi();
      setMobileNavOpen(false);
    });
  }, []);

  const bootstrapQuery = useQuery({
    queryKey: ["auth", "bootstrap", sessionVersion] as const,
    queryFn: async ({ signal }) => {
      const res = await bootstrapSession(signal);
      authStore.getState().setSessionToken(res.session_token ?? null);
      authStore.getState().setSessionInfo({
        sessionId: res.session_id,
        userId: res.user_id ?? null,
        email: res.email ?? null,
        isAnonymous: res.is_anonymous,
      });
      return res;
    },
    // Skip auto-bootstrap when offline (prevents retry churn after offline reset)
    // or when a registered user's session expired and needs explicit sign-in.
    enabled: !requiresReLogin && !isOffline,
    staleTime: Infinity,
    gcTime: 5 * 60_000,
    retry: (failureCount, error) => {
      if (failureCount >= 2 || isAbortError(error) || isOffline) {
        return false;
      }
      return isConnectionError(error);
    },
  });

  const sessionReady = bootstrapQuery.isSuccess && !requiresReLogin;

  const meQuery = useQuery({
    queryKey: queryKeys.auth.me(),
    queryFn: ({ signal }) => getMe(signal),
    enabled: sessionReady && !isOffline,
    staleTime: 60_000,
  });

  const workspacesQuery = useQuery({
    queryKey: queryKeys.workspaces.list(),
    queryFn: ({ signal }) => listWorkspaces(signal),
    enabled: sessionReady && !isOffline,
    staleTime: 30_000,
  });

  const workspaces = useMemo(
    () => workspacesQuery.data?.items ?? [],
    [workspacesQuery.data?.items],
  );

  const demoWorkspace = useMemo(() => workspaces.find((ws) => ws.is_demo) ?? null, [workspaces]);

  const urlWorkspaceId = searchParams.get("workspace");

  const activeWorkspace = useMemo<WorkspaceSummary | null>(() => {
    if (workspaces.length === 0) {
      return null;
    }
    if (urlWorkspaceId) {
      const fromUrl = workspaces.find((ws) => ws.id === urlWorkspaceId);
      if (fromUrl) {
        return fromUrl;
      }
    }
    if (storedWorkspaceId) {
      const fromStore = workspaces.find((ws) => ws.id === storedWorkspaceId);
      if (fromStore) {
        return fromStore;
      }
    }
    return demoWorkspace ?? workspaces[0] ?? null;
  }, [workspaces, urlWorkspaceId, storedWorkspaceId, demoWorkspace]);

  const activeWorkspaceId = activeWorkspace?.id ?? null;

  // Keep `ui-store.activeWorkspaceId` synchronized with the resolved workspace.
  useEffect(() => {
    if (activeWorkspaceId && activeWorkspaceId !== storedWorkspaceId) {
      setActiveWorkspaceId(activeWorkspaceId);
    }
  }, [activeWorkspaceId, storedWorkspaceId, setActiveWorkspaceId]);

  // Track slow initial bootstrap/workspace fetch to surface the Render Free wake-up notice
  // without issuing any background polling requests.
  const isInitialFetching =
    !isOffline &&
    !requiresReLogin &&
    ((bootstrapQuery.isPending && bootstrapQuery.fetchStatus === "fetching") ||
      (sessionReady && workspacesQuery.isPending && workspacesQuery.fetchStatus === "fetching"));

  useEffect(() => {
    if (!isInitialFetching) {
      waitStartedAtRef.current = null;
      const resetTimer = window.setTimeout(() => {
        setSlowWaitState({ isSlow: false, elapsedSec: 0 });
      }, 0);
      return () => {
        window.clearTimeout(resetTimer);
      };
    }

    if (waitStartedAtRef.current === null) {
      waitStartedAtRef.current = Date.now();
    }
    const slowTimer = window.setTimeout(() => {
      const elapsed =
        waitStartedAtRef.current !== null
          ? Math.max(1, Math.floor((Date.now() - waitStartedAtRef.current) / 1000))
          : 1;
      setSlowWaitState({ isSlow: true, elapsedSec: elapsed });
    }, slowRequestThresholdMs);

    const tickTimer = window.setInterval(() => {
      if (waitStartedAtRef.current !== null) {
        const elapsed = Math.max(1, Math.floor((Date.now() - waitStartedAtRef.current) / 1000));
        setSlowWaitState((prev) => (prev.isSlow ? { isSlow: true, elapsedSec: elapsed } : prev));
      }
    }, 1000);

    return () => {
      window.clearTimeout(slowTimer);
      window.clearInterval(tickTimer);
    };
  }, [isInitialFetching, slowRequestThresholdMs]);

  const isSlowWait = isInitialFetching && slowWaitState.isSlow;
  const coldStartElapsedSec = isInitialFetching ? slowWaitState.elapsedSec : 0;

  const bootstrapConnectionError =
    bootstrapQuery.isError && isConnectionError(bootstrapQuery.error) ? bootstrapQuery.error : null;
  const workspacesConnectionError =
    workspacesQuery.isError && isConnectionError(workspacesQuery.error)
      ? workspacesQuery.error
      : null;
  const hasConnectionFailure = Boolean(bootstrapConnectionError || workspacesConnectionError);
  const isColdStarting = !isOffline && (isSlowWait || hasConnectionFailure);

  const selectWorkspace = useCallback(
    (workspaceId: string) => {
      setActiveWorkspaceId(workspaceId);
      setActiveConversationId(null);
      const targetPath = isDocumentDetailRoute(pathname) ? "/documents" : pathname;
      router.replace(buildHrefWithWorkspace(targetPath, workspaceId));
    },
    [pathname, router, setActiveConversationId, setActiveWorkspaceId],
  );

  const handleWorkspaceDeleted = useCallback(
    (deletedWorkspaceId: string) => {
      const remaining = workspaces.filter((ws) => ws.id !== deletedWorkspaceId);
      const nextWorkspace = remaining.find((ws) => ws.is_demo) ?? remaining[0] ?? null;

      // Update list cache immediately and purge deleted-workspace caches so no stale 404 refetches fire.
      queryClient.setQueryData(queryKeys.workspaces.list(), { items: remaining });
      queryClient.removeQueries({ queryKey: queryKeys.workspaces.detail(deletedWorkspaceId) });
      queryClient.removeQueries({ queryKey: queryKeys.documents.lists(deletedWorkspaceId) });
      queryClient.removeQueries({ queryKey: queryKeys.chat.conversations(deletedWorkspaceId) });
      queryClient.removeQueries({ queryKey: queryKeys.evals.datasets(deletedWorkspaceId) });

      if (activeWorkspaceId === deletedWorkspaceId) {
        const nextId = nextWorkspace?.id ?? null;
        setActiveWorkspaceId(nextId);
        setActiveConversationId(null);
        const targetPath = isDocumentDetailRoute(pathname) ? "/documents" : pathname;
        router.replace(buildHrefWithWorkspace(targetPath, nextId));
      }

      void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.list() });
    },
    [
      activeWorkspaceId,
      pathname,
      queryClient,
      router,
      setActiveConversationId,
      setActiveWorkspaceId,
      workspaces,
    ],
  );

  const selectConversation = useCallback(
    (conversationId: string | null) => {
      setActiveConversationId(conversationId);
    },
    [setActiveConversationId],
  );

  const openAuthModal = useCallback((tab: AuthModalTab = "register") => {
    setAuthModalTab(tab);
    setAuthModalOpen(true);
  }, []);

  const closeAuthModal = useCallback(() => {
    setAuthModalOpen(false);
  }, []);

  const retryConnection = useCallback(() => {
    if (typeof navigator !== "undefined" && navigator.onLine) {
      setManualOnlineOverride(true);
    }
    if (!requiresReLogin && !bootstrapQuery.isSuccess) {
      void bootstrapQuery.refetch();
      return;
    }
    if (workspacesQuery.isError || !workspacesQuery.data) {
      void workspacesQuery.refetch();
    }
    if (meQuery.isError || !meQuery.data) {
      void meQuery.refetch();
    }
  }, [bootstrapQuery, meQuery, requiresReLogin, workspacesQuery]);

  const refetchWorkspaces = useCallback(() => {
    void workspacesQuery.refetch();
  }, [workspacesQuery]);

  const resetSession = useCallback(async () => {
    if (resettingRef.current) {
      return;
    }
    resettingRef.current = true;
    setIsResettingSession(true);
    try {
      await clearSession();
      toast.success("Session cleared. Starting fresh.");
      if (isDocumentDetailRoute(pathname)) {
        router.replace("/chat");
      } else if (urlWorkspaceId) {
        router.replace(pathname);
      }
    } finally {
      resettingRef.current = false;
      setIsResettingSession(false);
    }
  }, [pathname, router, urlWorkspaceId]);

  const me = meQuery.data ?? null;
  const isAnonymous = me ? me.is_anonymous : (authUser?.isAnonymous ?? true);
  const privacyNotices = useMemo(() => me?.privacy_notices ?? [], [me?.privacy_notices]);

  const value = useMemo<WorkbenchShellContextValue>(
    () => ({
      state: {
        workspaces,
        activeWorkspace,
        activeWorkspaceId,
        activeConversationId,
        isWorkspacesLoading:
          !isOffline &&
          !requiresReLogin &&
          (bootstrapQuery.isPending || (sessionReady && workspacesQuery.isPending)),
        isWorkspacesError: bootstrapQuery.isError || workspacesQuery.isError,
        workspacesError: bootstrapQuery.error ?? workspacesQuery.error ?? null,
        me,
        authStatus,
        isAnonymous,
        requiresReLogin,
        sidebarCollapsed,
        mobileNavOpen,
        authModalOpen,
        authModalTab,
        isOffline,
        isColdStarting,
        coldStartElapsedSec,
        bootstrapError: bootstrapConnectionError ?? workspacesConnectionError,
        isResettingSession,
      },
      actions: {
        selectWorkspace,
        handleWorkspaceDeleted,
        selectConversation,
        toggleSidebar,
        setSidebarCollapsed,
        setMobileNavOpen,
        openAuthModal,
        closeAuthModal,
        retryConnection,
        resetSession,
        refetchWorkspaces,
      },
      meta: {
        privacyNotices,
        demoWorkspace,
        isDemoActive: Boolean(activeWorkspace?.is_demo),
      },
    }),
    [
      activeConversationId,
      activeWorkspace,
      activeWorkspaceId,
      authModalOpen,
      authModalTab,
      authStatus,
      bootstrapConnectionError,
      bootstrapQuery.error,
      bootstrapQuery.isError,
      bootstrapQuery.isPending,
      closeAuthModal,
      coldStartElapsedSec,
      demoWorkspace,
      handleWorkspaceDeleted,
      isAnonymous,
      isColdStarting,
      isOffline,
      isResettingSession,
      me,
      mobileNavOpen,
      openAuthModal,
      privacyNotices,
      refetchWorkspaces,
      requiresReLogin,
      resetSession,
      retryConnection,
      selectConversation,
      selectWorkspace,
      sessionReady,
      setSidebarCollapsed,
      sidebarCollapsed,
      toggleSidebar,
      workspaces,
      workspacesConnectionError,
      workspacesQuery.error,
      workspacesQuery.isError,
      workspacesQuery.isPending,
    ],
  );

  return <WorkbenchShellContext value={value}>{children}</WorkbenchShellContext>;
}
