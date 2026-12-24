import { useStore } from "zustand";
import { createStore } from "zustand/vanilla";

import { getFrontendEnv, type AuthTransport } from "@/lib/schemas/env";

/**
 * Isolated `bearer` session token store — the SOLE production module permitted to access
 * browser `localStorage`.
 *
 * Security invariants:
 * - Only stores `{ v: 1, token: string }` (opaque revocable session token).
 * - Zero BYOK API keys, emails, PII, or user profiles ever enter browser storage.
 * - In `cookie` mode, browser storage is never read, written, or removed.
 */
export const BEARER_SESSION_STORAGE_KEY = "provena:bearer-session:v1";
const STORAGE_SCHEMA_VERSION = 1;

export type AuthStatus = "idle" | "bootstrapping" | "authenticated" | "unauthenticated" | "expired";
export type SessionResetReason = "clear_session" | "logged_out" | "token_rotated" | "expired";
export type UnauthorizedRecoveryOutcome =
  "bootstrapped" | "retry_with_current" | "relogin_required" | "none";

export interface AuthSessionInfo {
  sessionId: string;
  userId: string | null;
  email: string | null;
  isAnonymous: boolean;
}

export interface AuthTransportHooks {
  bootstrapAnonymous?: () => Promise<string | null>;
  logout?: () => Promise<void>;
}

export interface AuthStoreState {
  token: string | null;
  user: AuthSessionInfo | null;
  status: AuthStatus;
  requiresReLogin: boolean;
  sessionVersion: number;
  authTransport: AuthTransport;
  setSessionToken: (token: string | null) => void;
  setSessionInfo: (info: AuthSessionInfo | null) => void;
  clearStoredToken: () => void;
  markExpired: (requiresReLogin: boolean) => void;
}

type SessionResetListener = (reason: SessionResetReason) => void;

const resetListeners = new Set<SessionResetListener>();
let transportHooks: AuthTransportHooks = {};
let cachedToken: string | null = null;
let cacheLoaded = false;
let syncRefCount = 0;
let storageListenerRef: ((event: StorageEvent) => void) | null = null;
let visibilityListenerRef: (() => void) | null = null;
let recoveryInFlight: Promise<UnauthorizedRecoveryOutcome> | null = null;

function isBrowser(): boolean {
  return typeof window !== "undefined";
}

function getTransport(): AuthTransport {
  return getFrontendEnv().authTransport;
}

function parseStoredPayload(raw: string | null): string | null {
  if (!raw) {
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(raw);
    if (
      parsed !== null &&
      typeof parsed === "object" &&
      "v" in parsed &&
      "token" in parsed &&
      (parsed as { v: unknown }).v === STORAGE_SCHEMA_VERSION &&
      typeof (parsed as { token: unknown }).token === "string"
    ) {
      const token = (parsed as { token: string }).token.trim();
      return token.length > 0 ? token : null;
    }
    return null;
  } catch {
    return null;
  }
}

function readTokenFromStorage(): string | null {
  if (!isBrowser() || getTransport() !== "bearer") {
    return null;
  }
  if (cacheLoaded) {
    return cachedToken;
  }
  try {
    const raw = window.localStorage.getItem(BEARER_SESSION_STORAGE_KEY);
    cachedToken = parseStoredPayload(raw);
  } catch {
    cachedToken = null;
  }
  cacheLoaded = true;
  return cachedToken;
}

function writeTokenToStorage(token: string | null): void {
  if (getTransport() !== "bearer") {
    cachedToken = null;
    cacheLoaded = true;
    return;
  }
  cachedToken = token;
  cacheLoaded = true;
  if (!isBrowser()) {
    return;
  }
  try {
    if (token) {
      window.localStorage.setItem(
        BEARER_SESSION_STORAGE_KEY,
        JSON.stringify({ v: STORAGE_SCHEMA_VERSION, token }),
      );
    } else {
      window.localStorage.removeItem(BEARER_SESSION_STORAGE_KEY);
    }
  } catch {
    // Private browsing, disabled storage, or quota exceeded: keep in-memory state consistent.
  }
}

function invalidateTokenCache(): void {
  cacheLoaded = false;
  cachedToken = null;
}

function notifySessionReset(reason: SessionResetReason): void {
  for (const listener of resetListeners) {
    listener(reason);
  }
}

export const authStore = createStore<AuthStoreState>()((set) => ({
  token: null,
  user: null,
  status: "idle",
  requiresReLogin: false,
  sessionVersion: 0,
  authTransport: "cookie",

  setSessionToken: (token) => {
    const transport = getTransport();
    const cleaned = token?.trim() || null;
    if (transport !== "bearer") {
      set({ authTransport: transport, token: null });
      return;
    }
    writeTokenToStorage(cleaned);
    set({
      authTransport: transport,
      token: cleaned,
      status: cleaned ? "authenticated" : "unauthenticated",
      requiresReLogin: false,
    });
  },

  setSessionInfo: (info) => {
    set({
      user: info,
      status: info ? "authenticated" : "unauthenticated",
      requiresReLogin: false,
      authTransport: getTransport(),
    });
  },

  clearStoredToken: () => {
    const transport = getTransport();
    if (transport === "bearer") {
      writeTokenToStorage(null);
    } else {
      cachedToken = null;
      cacheLoaded = true;
    }
    set((prev) => ({
      authTransport: transport,
      token: null,
      user: null,
      status: "unauthenticated",
      sessionVersion: prev.sessionVersion + 1,
    }));
  },

  markExpired: (requiresReLogin) => {
    const transport = getTransport();
    if (transport === "bearer") {
      writeTokenToStorage(null);
    }
    set((prev) => ({
      authTransport: transport,
      token: null,
      user: null,
      status: "expired",
      requiresReLogin,
      sessionVersion: prev.sessionVersion + 1,
    }));
  },
}));

/** Hydrates the current bearer session token into Zustand state (no-op in `cookie` mode). */
export function hydrateFromStorage(): string | null {
  const transport = getTransport();
  if (transport !== "bearer") {
    authStore.setState({ authTransport: transport, token: null });
    return null;
  }
  invalidateTokenCache();
  const token = readTokenFromStorage();
  authStore.setState((prev) => ({
    authTransport: transport,
    token,
    status: token ? "authenticated" : prev.status === "expired" ? "expired" : "unauthenticated",
  }));
  return token;
}

/** Returns the active bearer token (reads through the in-memory cache), or `null` in cookie mode. */
export function getBearerToken(): string | null {
  if (getTransport() !== "bearer") {
    return null;
  }
  const stateToken = authStore.getState().token;
  if (stateToken) {
    return stateToken;
  }
  const stored = readTokenFromStorage();
  if (stored) {
    authStore.setState({ token: stored, authTransport: "bearer" });
  }
  return stored;
}

export function setAuthTransportHooks(hooks: AuthTransportHooks): void {
  transportHooks = { ...transportHooks, ...hooks };
}

export function subscribeSessionReset(listener: SessionResetListener): () => void {
  resetListeners.add(listener);
  return () => {
    resetListeners.delete(listener);
  };
}

function handleStorageEvent(event: StorageEvent): void {
  if (getTransport() !== "bearer" || !isBrowser()) {
    return;
  }
  if (event.storageArea && event.storageArea !== window.localStorage) {
    return;
  }
  if (event.key !== BEARER_SESSION_STORAGE_KEY && event.key !== null) {
    return;
  }

  invalidateTokenCache();
  const nextToken = event.key === null ? null : parseStoredPayload(event.newValue);
  const prevToken = authStore.getState().token;

  if (nextToken === prevToken) {
    return;
  }

  cachedToken = nextToken;
  cacheLoaded = true;

  if (!nextToken) {
    authStore.setState((prev) => ({
      authTransport: "bearer",
      token: null,
      user: null,
      status: "unauthenticated",
      requiresReLogin: false,
      sessionVersion: prev.sessionVersion + 1,
    }));
    notifySessionReset("logged_out");
    return;
  }

  authStore.setState((prev) => ({
    authTransport: "bearer",
    token: nextToken,
    user: null,
    status: "authenticated",
    requiresReLogin: false,
    sessionVersion: prev.sessionVersion + 1,
  }));
  notifySessionReset("token_rotated");
}

function handleVisibilityChange(): void {
  if (getTransport() !== "bearer" || !isBrowser()) {
    return;
  }
  if (document.visibilityState === "visible") {
    invalidateTokenCache();
    const token = readTokenFromStorage();
    if (token !== authStore.getState().token) {
      authStore.setState((prev) => ({
        authTransport: "bearer",
        token,
        user: null,
        status: token ? "authenticated" : "unauthenticated",
        sessionVersion: prev.sessionVersion + 1,
      }));
      notifySessionReset(token ? "token_rotated" : "logged_out");
    }
  }
}

/**
 * Registers a single deduplicated `window` `storage` + `visibilitychange` listener
 * for cross-tab logout, account upgrade, and session reset synchronization.
 */
export function initAuthSync(): () => void {
  if (!isBrowser()) {
    return () => {};
  }

  syncRefCount += 1;
  if (!storageListenerRef) {
    storageListenerRef = handleStorageEvent;
    window.addEventListener("storage", storageListenerRef);
  }
  if (!visibilityListenerRef) {
    visibilityListenerRef = handleVisibilityChange;
    document.addEventListener("visibilitychange", visibilityListenerRef);
  }

  let released = false;
  return () => {
    if (released) {
      return;
    }
    released = true;
    syncRefCount = Math.max(0, syncRefCount - 1);
    if (syncRefCount === 0) {
      if (storageListenerRef) {
        window.removeEventListener("storage", storageListenerRef);
        storageListenerRef = null;
      }
      if (visibilityListenerRef) {
        document.removeEventListener("visibilitychange", visibilityListenerRef);
        visibilityListenerRef = null;
      }
    }
  };
}

/**
 * Best-effort session reset: attempts `POST /api/v1/auth/logout`, and unconditionally
 * wipes in-memory state + `localStorage` (broadcasting to sibling tabs) and notifies
 * session-reset subscribers in `finally` — even when `401` or offline.
 */
export async function clearSession(options?: { logoutFn?: () => Promise<void> }): Promise<void> {
  const logoutFn = options?.logoutFn ?? transportHooks.logout;
  try {
    if (logoutFn) {
      await logoutFn();
    }
  } catch {
    // Best-effort revocation only; local state must still be cleared in `finally`.
  } finally {
    const transport = getTransport();
    if (transport === "bearer") {
      writeTokenToStorage(null);
    } else {
      cachedToken = null;
      cacheLoaded = true;
    }
    authStore.setState((prev) => ({
      authTransport: transport,
      token: null,
      user: null,
      status: "unauthenticated",
      requiresReLogin: false,
      sessionVersion: prev.sessionVersion + 1,
    }));
    notifySessionReset("clear_session");
  }
}

/**
 * Single-flight `401` recovery guard.
 * - Prevents resurrecting a session if a sibling tab already cleared or rotated the token.
 * - Flags `requiresReLogin: true` for mid-session expiry of a registered account.
 * - Otherwise attempts a single anonymous session re-bootstrap via bound hook.
 */
export async function recoverFromUnauthorized(options: {
  failedToken: string | null;
  isRegistered?: boolean;
}): Promise<UnauthorizedRecoveryOutcome> {
  if (recoveryInFlight) {
    return recoveryInFlight;
  }

  const run = async (): Promise<UnauthorizedRecoveryOutcome> => {
    const transport = getTransport();
    const state = authStore.getState();

    if (transport === "bearer") {
      const currentToken = state.token;
      if (currentToken !== options.failedToken) {
        return currentToken ? "retry_with_current" : "none";
      }
    }

    const wasRegistered =
      options.isRegistered ?? (state.user !== null && state.user.isAnonymous === false);

    if (wasRegistered) {
      authStore.getState().markExpired(true);
      notifySessionReset("expired");
      return "relogin_required";
    }

    authStore.getState().markExpired(false);
    notifySessionReset("expired");

    const bootstrap = transportHooks.bootstrapAnonymous;
    if (!bootstrap) {
      return "none";
    }

    try {
      authStore.setState({ status: "bootstrapping" });
      const newToken = await bootstrap();
      if (transport === "bearer" && !newToken) {
        authStore.setState({ status: "unauthenticated" });
        return "none";
      }
      authStore.setState({
        status: "authenticated",
        requiresReLogin: false,
        authTransport: transport,
      });
      return "bootstrapped";
    } catch {
      authStore.setState({ status: "unauthenticated" });
      return "none";
    }
  };

  recoveryInFlight = run().finally(() => {
    recoveryInFlight = null;
  });
  return recoveryInFlight;
}

export function useAuthStore<T>(selector: (state: AuthStoreState) => T): T {
  return useStore(authStore, selector);
}

/** Resets module-level listeners, hooks, cache, and store state strictly for unit tests. */
export function resetAuthStoreForTests(): void {
  if (isBrowser()) {
    if (storageListenerRef) {
      window.removeEventListener("storage", storageListenerRef);
      storageListenerRef = null;
    }
    if (visibilityListenerRef) {
      document.removeEventListener("visibilitychange", visibilityListenerRef);
      visibilityListenerRef = null;
    }
  }
  syncRefCount = 0;
  resetListeners.clear();
  transportHooks = {};
  cachedToken = null;
  cacheLoaded = false;
  recoveryInFlight = null;
  authStore.setState({
    token: null,
    user: null,
    status: "idle",
    requiresReLogin: false,
    sessionVersion: 0,
    authTransport: getTransport(),
  });
}
