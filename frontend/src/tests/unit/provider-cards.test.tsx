import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ProviderCardGrid } from "@/components/settings/provider-card-grid";
import { clearSession } from "@/lib/state/auth-store";

import { createMockSettings, mockCatalog } from "./settings-fixtures";

afterEach(() => {
  cleanup();
});

describe("ProviderCardGrid", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("renders primary and embedding/reranker cards with masked keys, privacy notices, and OpenRouter deny toggle", () => {
    render(
      <ProviderCardGrid
        catalog={mockCatalog}
        credentials={createMockSettings().credentials}
        savingProviders={new Set()}
        testingProviders={new Set()}
        removingProviders={new Set()}
        onSaveCredential={vi.fn()}
        onTestConnection={vi.fn()}
        onRemoveCredential={vi.fn()}
      />,
    );

    expect(screen.getByText("OpenRouter")).toBeInTheDocument();
    expect(screen.getByText("Google Studio")).toBeInTheDocument();
    expect(screen.getByText("OpenAI")).toBeInTheDocument();
    expect(screen.getByText("Anthropic")).toBeInTheDocument();
    expect(screen.getByText("Groq")).toBeInTheDocument();
    expect(screen.getByText("Custom OpenAI-Compatible")).toBeInTheDocument();
    expect(screen.getByText("Embedding & Reranker Providers")).toBeInTheDocument();
    expect(screen.getByText("Cloud Vector Pool")).toBeInTheDocument();
    expect(screen.getByText("Rerank Studio")).toBeInTheDocument();

    expect(screen.getByText("••••98ab")).toBeInTheDocument();
    expect(screen.getByText("Connected (320ms)")).toBeInTheDocument();
    expect(screen.getByText(/data_collection: deny/i)).toBeInTheDocument();
    expect(screen.getByText(/narrows eligible free-tier pools/i)).toBeInTheDocument();
    expect(screen.getByText(/Free-tier requests may be logged/i)).toBeInTheDocument();
  });

  it("saves write-only key without touching localStorage and clears draft input after save", async () => {
    const onSaveCredential = vi.fn().mockResolvedValue(undefined);

    render(
      <ProviderCardGrid
        catalog={mockCatalog}
        credentials={createMockSettings().credentials}
        savingProviders={new Set()}
        testingProviders={new Set()}
        removingProviders={new Set()}
        onSaveCredential={onSaveCredential}
        onTestConnection={vi.fn()}
        onRemoveCredential={vi.fn()}
      />,
    );

    const keyInput = screen.getByLabelText("API Key (write-only)", {
      selector: "#provider-key-openai",
    }) as HTMLInputElement;

    expect(keyInput.type).toBe("password");
    fireEvent.change(keyInput, { target: { value: "fake-secret-value-1234" } });
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);

    const card = document.querySelector('[data-slot="provider-card-openai"]') as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "Save Key" }));

    await waitFor(() => {
      expect(onSaveCredential).toHaveBeenCalledWith({
        providerId: "openai",
        api_key: "fake-secret-value-1234",
        custom_base_url: null,
        is_active: true,
        data_collection_deny: false,
      });
    });

    await waitFor(() => {
      expect(keyInput.value).toBe("");
    });
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("preserves stored keys when toggling active or data_collection_deny (sends api_key: null)", async () => {
    const onSaveCredential = vi.fn().mockResolvedValue(undefined);

    render(
      <ProviderCardGrid
        catalog={mockCatalog}
        credentials={createMockSettings().credentials}
        savingProviders={new Set()}
        testingProviders={new Set()}
        removingProviders={new Set()}
        onSaveCredential={onSaveCredential}
        onTestConnection={vi.fn()}
        onRemoveCredential={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("switch", { name: "Deny data collection for OpenRouter" }));
    await waitFor(() => {
      expect(onSaveCredential).toHaveBeenCalledWith({
        providerId: "openrouter",
        api_key: null,
        custom_base_url: null,
        is_active: true,
        data_collection_deny: true,
      });
    });

    fireEvent.click(screen.getByRole("switch", { name: "Enable OpenRouter" }));
    await waitFor(() => {
      expect(onSaveCredential).toHaveBeenCalledWith({
        providerId: "openrouter",
        api_key: null,
        custom_base_url: null,
        is_active: false,
        data_collection_deny: false,
      });
    });
  });

  it("validates custom endpoint URL and displays exact probe success or error reasons", async () => {
    const onTestConnection = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        latency_ms: 145,
        error_code: null,
        error_message: null,
      })
      .mockResolvedValueOnce({
        ok: false,
        latency_ms: 48,
        error_code: "PROVIDER_AUTH_FAILED",
        error_message: "Rejected API key (401).",
      });

    render(
      <ProviderCardGrid
        catalog={mockCatalog}
        credentials={createMockSettings().credentials}
        savingProviders={new Set()}
        testingProviders={new Set()}
        removingProviders={new Set()}
        onSaveCredential={vi.fn()}
        onTestConnection={onTestConnection}
        onRemoveCredential={vi.fn()}
      />,
    );

    const customCard = document.querySelector(
      '[data-slot="provider-card-custom_openai"]',
    ) as HTMLElement;
    const urlInput = within(customCard).getByLabelText("Base URL");
    const keyInput = within(customCard).getByLabelText("API Key (write-only)");

    fireEvent.change(urlInput, { target: { value: "ftp://invalid.example" } });
    fireEvent.change(keyInput, { target: { value: "draft-key-99" } });
    fireEvent.click(within(customCard).getByRole("button", { name: "Save Key" }));
    expect(
      await within(customCard).findByText(/valid http\(s\) endpoint URL/i),
    ).toBeInTheDocument();

    fireEvent.change(urlInput, { target: { value: "https://custom.example/v1" } });
    fireEvent.click(within(customCard).getByRole("button", { name: "Test Connection" }));
    expect(await within(customCard).findByText("Connected (145ms)")).toBeInTheDocument();

    fireEvent.click(within(customCard).getByRole("button", { name: "Test Connection" }));
    expect(await within(customCard).findByText("Rejected API key (401).")).toBeInTheDocument();
  });

  it("clears unsaved draft API keys on session reset and removes keys after confirmation", async () => {
    const onRemoveCredential = vi.fn().mockResolvedValue(undefined);

    render(
      <ProviderCardGrid
        catalog={mockCatalog}
        credentials={createMockSettings().credentials}
        savingProviders={new Set()}
        testingProviders={new Set()}
        removingProviders={new Set()}
        onSaveCredential={vi.fn()}
        onTestConnection={vi.fn()}
        onRemoveCredential={onRemoveCredential}
      />,
    );

    const orCard = document.querySelector('[data-slot="provider-card-openrouter"]') as HTMLElement;
    const replaceInput = within(orCard).getByLabelText(
      "Replace API Key (write-only)",
    ) as HTMLInputElement;

    fireEvent.change(replaceInput, { target: { value: "unsaved-temp-key" } });
    expect(replaceInput.value).toBe("unsaved-temp-key");

    await act(async () => {
      await clearSession();
    });
    await waitFor(() => {
      expect(replaceInput.value).toBe("");
    });

    fireEvent.click(within(orCard).getByRole("button", { name: "Remove Key" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove Key" }));

    await waitFor(() => {
      expect(onRemoveCredential).toHaveBeenCalledWith("openrouter");
    });
  });

  it("disables actions cleanly when per-provider mutations are pending and renders empty state", () => {
    const { rerender } = render(
      <ProviderCardGrid
        catalog={mockCatalog}
        credentials={createMockSettings().credentials}
        savingProviders={new Set(["openrouter"])}
        testingProviders={new Set()}
        removingProviders={new Set()}
        onSaveCredential={vi.fn()}
        onTestConnection={vi.fn()}
        onRemoveCredential={vi.fn()}
      />,
    );

    const orCard = document.querySelector('[data-slot="provider-card-openrouter"]') as HTMLElement;
    expect(within(orCard).getByRole("button", { name: "Saving…" })).toBeDisabled();
    expect(within(orCard).getByRole("button", { name: "Test Connection" })).toBeDisabled();
    expect(within(orCard).getByRole("button", { name: "Remove Key" })).toBeDisabled();

    rerender(
      <ProviderCardGrid
        catalog={{ ...mockCatalog, providers: [], models: [], embedding_profiles: [] }}
        credentials={[]}
        savingProviders={new Set()}
        testingProviders={new Set()}
        removingProviders={new Set()}
        onSaveCredential={vi.fn()}
        onTestConnection={vi.fn()}
        onRemoveCredential={vi.fn()}
      />,
    );

    expect(screen.getByText("No providers configured in catalog")).toBeInTheDocument();
  });
});
