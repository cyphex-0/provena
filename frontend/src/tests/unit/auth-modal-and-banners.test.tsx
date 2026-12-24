import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthModal } from "@/components/layout/auth-modal";
import { ConnectionBanner } from "@/components/layout/connection-banner";
import { PrivacyBanner } from "@/components/layout/privacy-banner";
import { WorkbenchShellProvider, useWorkbenchShell } from "@/components/layout/workbench-context";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ApiError } from "@/lib/api/errors";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import { authStore, resetAuthStoreForTests } from "@/lib/state/auth-store";
import { useUiStore } from "@/lib/state/ui-store";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/chat",
  useSearchParams: () => new URLSearchParams(),
}));

const mockBootstrapSession = vi.fn();
const mockGetMe = vi.fn();
const mockRegisterAccount = vi.fn();
const mockLoginAccount = vi.fn();
const mockListWorkspaces = vi.fn();

vi.mock("@/lib/api/endpoints/auth", () => ({
  bootstrapSession: (...args: unknown[]) => mockBootstrapSession(...args),
  getMe: (...args: unknown[]) => mockGetMe(...args),
  logoutAccount: vi.fn(),
  registerAccount: (...args: unknown[]) => mockRegisterAccount(...args),
  loginAccount: (...args: unknown[]) => mockLoginAccount(...args),
}));

vi.mock("@/lib/api/endpoints/workspaces", () => ({
  listWorkspaces: (...args: unknown[]) => mockListWorkspaces(...args),
  createWorkspace: vi.fn(),
  updateWorkspace: vi.fn(),
  deleteWorkspace: vi.fn(),
}));

function OpenAuthTrigger() {
  const { actions } = useWorkbenchShell();
  return (
    <button type="button" onClick={() => actions.openAuthModal("register")}>
      Open Auth
    </button>
  );
}

function renderWithShell(node: React.ReactNode, slowRequestThresholdMs?: number) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delayDuration={0}>
        <WorkbenchShellProvider slowRequestThresholdMs={slowRequestThresholdMs}>
          {node}
        </WorkbenchShellProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "cookie");
  resetFrontendEnvCache();
  resetAuthStoreForTests();
  useUiStore.getState().resetUi();

  mockBootstrapSession.mockReset();
  mockGetMe.mockReset();
  mockRegisterAccount.mockReset();
  mockLoginAccount.mockReset();
  mockListWorkspaces.mockReset();

  mockBootstrapSession.mockResolvedValue({
    session_id: "sess-auth",
    is_anonymous: true,
    user_id: null,
    email: null,
    auth_transport: "cookie",
    session_token: null,
  });
  mockGetMe.mockResolvedValue({
    session_id: "sess-auth",
    is_anonymous: true,
    user_id: null,
    email: null,
    auth_transport: "cookie",
    turnstile_mode: "off",
    upload_strategy: "direct_backend",
    privacy_notices: [
      "Free-tier AI providers may log prompts for safety monitoring.",
      "Switch to BYOK in Provider Settings for private API keys.",
    ],
  });
  mockListWorkspaces.mockResolvedValue({ items: [] });

  if (typeof globalThis.ResizeObserver === "undefined") {
    globalThis.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllEnvs();
  resetFrontendEnvCache();
  Object.defineProperty(window.navigator, "onLine", {
    configurable: true,
    value: true,
  });
});

describe("AuthModal, PrivacyBanner & ConnectionBanner", () => {
  it("validates and submits register and login flows in AuthModal", async () => {
    mockRegisterAccount.mockResolvedValueOnce({
      user_id: "user-1",
      email: "auditor@provena.test",
      is_anonymous: false,
      migrated_workspaces: 2,
      migrated_credentials: 1,
      session_token: null,
    });
    mockLoginAccount.mockResolvedValueOnce({
      user_id: "user-1",
      email: "auditor@provena.test",
      is_anonymous: false,
      merged_workspaces: 1,
      session_token: null,
    });

    renderWithShell(
      <>
        <OpenAuthTrigger />
        <AuthModal />
      </>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Auth" }));
    fireEvent.click(await screen.findByRole("button", { name: "Create Account & Save Progress" }));

    expect(await screen.findByText("Enter a valid email address.")).toBeInTheDocument();
    expect(screen.getByText("Password must be at least 8 characters.")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "Auditor@Provena.test" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "securepass123" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create Account & Save Progress" }));

    await waitFor(() => {
      expect(mockRegisterAccount).toHaveBeenCalledWith({
        email: "auditor@provena.test",
        password: "securepass123",
      });
    });

    // Re-open and test login with merge checkbox toggled on.
    fireEvent.click(screen.getByRole("button", { name: "Open Auth" }));
    const signInTab = await screen.findByRole("tab", { name: "Sign In" });
    fireEvent.mouseDown(signInTab);
    fireEvent.click(signInTab);

    fireEvent.change(await screen.findByLabelText("Email address"), {
      target: { value: "auditor@provena.test" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "securepass123" },
    });
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));

    await waitFor(() => {
      expect(mockLoginAccount).toHaveBeenCalledWith({
        email: "auditor@provena.test",
        password: "securepass123",
        merge_anonymous_workspaces: true,
      });
    });
  });

  it("renders dynamic PrivacyBanner notices and collapses to a recoverable chip", async () => {
    renderWithShell(<PrivacyBanner />);

    expect(
      await screen.findByText("Free-tier AI providers may log prompts for safety monitoring."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(
      screen.getByText("Switch to BYOK in Provider Settings for private API keys."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Collapse privacy notice" }));
    const chip = screen.getByRole("button", { name: "Show privacy notice" });
    expect(chip).toBeInTheDocument();
    expect(chip).toHaveTextContent("Privacy notice");

    fireEvent.click(chip);
    expect(
      screen.getByText("Free-tier AI providers may log prompts for safety monitoring."),
    ).toBeInTheDocument();
  });

  it("displays friendly cold-start wake-up banner when server returns 503 or wakes slowly", async () => {
    vi.useFakeTimers();
    const err503 = new ApiError({ code: "INTERNAL_ERROR", status: 503 });
    mockBootstrapSession
      .mockRejectedValueOnce(err503)
      .mockRejectedValueOnce(err503)
      .mockRejectedValueOnce(err503)
      .mockResolvedValueOnce({
        session_id: "sess-recovered",
        is_anonymous: true,
        user_id: null,
        email: null,
        auth_transport: "cookie",
        session_token: null,
      });

    renderWithShell(<ConnectionBanner />, 50);

    // Exhaust bootstrapQuery's bounded retry (retry: 2 with exponential backoff: 1s + 2s).
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });

    expect(screen.getByText(/about 60 seconds to wake from sleep/i)).toBeInTheDocument();
    expect(mockBootstrapSession).toHaveBeenCalledTimes(3);

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Retry now" }));
      await vi.advanceTimersByTimeAsync(50);
    });

    expect(mockBootstrapSession).toHaveBeenCalledTimes(4);
    expect(screen.queryByText(/about 60 seconds to wake from sleep/i)).not.toBeInTheDocument();
  });

  it("shows wake-up progress message during slow initial bootstrap", async () => {
    vi.useFakeTimers();
    mockBootstrapSession.mockImplementationOnce(() => new Promise(() => {}));

    renderWithShell(<ConnectionBanner />, 40);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1100);
    });

    expect(screen.getByText(/about 60 seconds to wake up/i)).toBeInTheDocument();
    expect(screen.getByText(/elapsed/i)).toBeInTheDocument();
  });

  it("shows offline notice and expired-session Sign In action cleanly", async () => {
    renderWithShell(
      <>
        <ConnectionBanner />
        <AuthModal />
      </>,
    );

    act(() => {
      window.dispatchEvent(new Event("offline"));
    });
    expect(await screen.findByText(/you appear to be offline/i)).toBeInTheDocument();

    act(() => {
      window.dispatchEvent(new Event("online"));
      authStore.getState().markExpired(true);
    });

    expect(
      await screen.findByText("Your account session expired. Sign in again to continue."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });
});
