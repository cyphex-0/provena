import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetFrontendEnvCache } from "@/lib/schemas/env";
import {
  authStore,
  BEARER_SESSION_STORAGE_KEY,
  clearSession,
  hydrateFromStorage,
  initAuthSync,
  recoverFromUnauthorized,
  resetAuthStoreForTests,
  setAuthTransportHooks,
  subscribeSessionReset,
} from "@/lib/state/auth-store";

beforeEach(() => {
  window.localStorage.clear();
  vi.unstubAllEnvs();
  resetFrontendEnvCache();
  resetAuthStoreForTests();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  resetFrontendEnvCache();
  resetAuthStoreForTests();
});

describe("auth-store cookie mode isolation", () => {
  it("never reads, writes, or removes localStorage in cookie mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "cookie");
    resetFrontendEnvCache();
    resetAuthStoreForTests();

    const getSpy = vi.spyOn(Storage.prototype, "getItem");
    const setSpy = vi.spyOn(Storage.prototype, "setItem");
    const removeSpy = vi.spyOn(Storage.prototype, "removeItem");

    authStore.getState().setSessionToken("ignored-in-cookie-mode");
    hydrateFromStorage();
    await clearSession();

    expect(getSpy).not.toHaveBeenCalled();
    expect(setSpy).not.toHaveBeenCalled();
    expect(removeSpy).not.toHaveBeenCalled();
    expect(authStore.getState().token).toBeNull();
  });
});

describe("auth-store bearer persistence and cross-tab sync", () => {
  it("persists minimal versioned token for F5 reload and ignores corrupt JSON", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    resetAuthStoreForTests();

    authStore.getState().setSessionToken("opaque-tok-1");
    expect(JSON.parse(window.localStorage.getItem(BEARER_SESSION_STORAGE_KEY) ?? "{}")).toEqual({
      v: 1,
      token: "opaque-tok-1",
    });

    // Simulate hard reload (F5): reset in-memory store without clearing browser storage.
    authStore.setState({ token: null, status: "idle", user: null, requiresReLogin: false });
    const rehydrated = hydrateFromStorage();
    expect(rehydrated).toBe("opaque-tok-1");
    expect(authStore.getState().token).toBe("opaque-tok-1");

    // Corrupt or wrong-version entries fail safely without throwing.
    window.localStorage.setItem(BEARER_SESSION_STORAGE_KEY, "{broken-json");
    expect(hydrateFromStorage()).toBeNull();
    window.localStorage.setItem(
      BEARER_SESSION_STORAGE_KEY,
      JSON.stringify({ v: 99, token: "old-schema" }),
    );
    expect(hydrateFromStorage()).toBeNull();
  });

  it("syncs cross-tab logout and account upgrade via deduplicated storage listener", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    resetAuthStoreForTests();

    const addSpy = vi.spyOn(window, "addEventListener");
    const unsub1 = initAuthSync();
    const unsub2 = initAuthSync();
    const storageAdds = addSpy.mock.calls.filter(([name]) => name === "storage");
    expect(storageAdds).toHaveLength(1);

    const resetEvents: string[] = [];
    const unsubReset = subscribeSessionReset((reason) => resetEvents.push(reason));

    authStore.getState().setSessionToken("tab-a-tok");
    const startVersion = authStore.getState().sessionVersion;

    // Sibling tab upgrades/rotates token.
    window.dispatchEvent(
      new StorageEvent("storage", {
        key: BEARER_SESSION_STORAGE_KEY,
        newValue: JSON.stringify({ v: 1, token: "tab-b-upgraded" }),
        storageArea: window.localStorage,
      }),
    );
    expect(authStore.getState().token).toBe("tab-b-upgraded");
    expect(authStore.getState().sessionVersion).toBe(startVersion + 1);
    expect(resetEvents).toContain("token_rotated");

    // Sibling tab logs out (key removed).
    window.dispatchEvent(
      new StorageEvent("storage", {
        key: BEARER_SESSION_STORAGE_KEY,
        newValue: null,
        storageArea: window.localStorage,
      }),
    );
    expect(authStore.getState().token).toBeNull();
    expect(authStore.getState().status).toBe("unauthenticated");
    expect(authStore.getState().sessionVersion).toBe(startVersion + 2);
    expect(resetEvents).toContain("logged_out");

    unsubReset();
    unsub1();
    unsub2();
  });

  it("wipes localStorage and notifies reset listeners in clearSession() even on 401 or offline", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    resetAuthStoreForTests();

    const resetReasons: string[] = [];
    subscribeSessionReset((reason) => resetReasons.push(reason));

    authStore.getState().setSessionToken("tok-offline");
    setAuthTransportHooks({
      logout: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
    });

    await clearSession();
    expect(authStore.getState().token).toBeNull();
    expect(window.localStorage.getItem(BEARER_SESSION_STORAGE_KEY)).toBeNull();
    expect(resetReasons).toEqual(["clear_session"]);

    authStore.getState().setSessionToken("tok-401");
    setAuthTransportHooks({
      logout: vi.fn().mockRejectedValue(Object.assign(new Error("Unauthorized"), { status: 401 })),
    });

    await clearSession();
    expect(authStore.getState().token).toBeNull();
    expect(window.localStorage.getItem(BEARER_SESSION_STORAGE_KEY)).toBeNull();
    expect(resetReasons).toEqual(["clear_session", "clear_session"]);
  });

  it("does not resurrect a session on 401 when another tab already cleared the token", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    resetAuthStoreForTests();

    const bootstrapMock = vi.fn(async () => "resurrected");
    setAuthTransportHooks({ bootstrapAnonymous: bootstrapMock });

    // Token already cleared by another tab before in-flight 401 returned.
    authStore.getState().clearStoredToken();
    const outcome = await recoverFromUnauthorized({ failedToken: "old-tab-token" });

    expect(outcome).toBe("none");
    expect(bootstrapMock).not.toHaveBeenCalled();
  });

  it("flags requiresReLogin on mid-session 401 of a registered account", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    resetAuthStoreForTests();

    const bootstrapMock = vi.fn(async () => "should-not-anon");
    setAuthTransportHooks({ bootstrapAnonymous: bootstrapMock });

    authStore.getState().setSessionToken("reg-tok");
    authStore.getState().setSessionInfo({
      sessionId: "11111111-1111-4111-8111-111111111111",
      userId: "22222222-2222-4222-8222-222222222222",
      email: "user@example.com",
      isAnonymous: false,
    });

    const outcome = await recoverFromUnauthorized({ failedToken: "reg-tok" });
    expect(outcome).toBe("relogin_required");
    expect(authStore.getState().requiresReLogin).toBe(true);
    expect(authStore.getState().status).toBe("expired");
    expect(authStore.getState().token).toBeNull();
    expect(bootstrapMock).not.toHaveBeenCalled();
  });
});
