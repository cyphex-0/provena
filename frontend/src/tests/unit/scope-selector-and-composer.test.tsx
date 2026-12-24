import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Composer } from "@/components/chat/composer";
import { ScopeSelector } from "@/components/chat/scope-selector";
import { StatusPills } from "@/components/chat/status-pills";
import type { ChatScopeSelection } from "@/components/chat/types";
import { TurnstileGate } from "@/components/demo/turnstile-gate";
import type { DocumentItem } from "@/lib/api/endpoints/documents";

vi.mock("next-themes", () => ({
  useTheme: () => ({ resolvedTheme: "light", setTheme: vi.fn() }),
}));

vi.mock("@marsidev/react-turnstile", () => ({
  Turnstile: ({ siteKey, onSuccess }: { siteKey: string; onSuccess?: (token: string) => void }) => (
    <button
      type="button"
      data-testid="mock-turnstile-widget"
      data-site-key={siteKey}
      onClick={() => onSuccess?.("ts-token-verified")}
    >
      Verify human
    </button>
  ),
}));

function makeDoc(id: string, filename: string, status: string, tags: string[]): DocumentItem {
  return {
    id,
    workspace_id: "ws-1",
    filename,
    sanitized_filename: filename,
    mime_type: "application/pdf",
    doc_type: "digital",
    page_count: 2,
    size_bytes: 1024,
    content_sha256: `hash-${id}`,
    status,
    tags,
    document_date: "2025-01-01",
    document_year: 2025,
    date_source: "auto",
    version_group_id: null,
    version_label: null,
    supersedes_document_ids: [],
    has_low_ocr_pages: false,
    ready_pages: 2,
    failed_pages: 0,
    pending_vision_pages: 0,
    created_at: "2026-12-25T00:00:00Z",
    updated_at: "2026-12-25T00:00:00Z",
  };
}

const DOCS_3 = [
  makeDoc("d1", "Policy_2023.pdf", "ready", ["2023", "policy"]),
  makeDoc("d2", "Annexure_B.pdf", "partial", ["2024"]),
  makeDoc("d3", "Amendment_2025.pdf", "pending_vision_limit", ["2025", "amendment"]),
  makeDoc("d4", "Uploading_Now.pdf", "processing", ["2025"]),
  makeDoc("d5", "Corrupt.pdf", "failed", ["bad"]),
];

describe("ScopeSelector", () => {
  afterEach(() => cleanup());

  it("updates All Documents (N) dynamically from searchable docs and supports doc/tag filter + Reset Scope", () => {
    const onChange = vi.fn();
    const allScope: ChatScopeSelection = { mode: "all", documentIds: [], tags: [] };

    const { rerender } = render(
      <ScopeSelector
        workspaceName="Banking Demo"
        documents={DOCS_3}
        scope={allScope}
        onChange={onChange}
      />,
    );

    // Only ready/partial/pending_vision_limit count (3 of 5).
    expect(screen.getByRole("button", { name: /All Documents \(3\)/i })).toBeInTheDocument();

    const docs5 = [
      ...DOCS_3.slice(0, 3),
      makeDoc("d6", "Notice_BN_2025.pdf", "ready", ["2025"]),
      makeDoc("d7", "ADR_2025.md", "ready", ["2025"]),
    ];
    rerender(
      <ScopeSelector
        workspaceName="Banking Demo"
        documents={docs5}
        scope={allScope}
        onChange={onChange}
      />,
    );

    const trigger = screen.getByRole("button", { name: /All Documents \(5\)/i });
    fireEvent.click(trigger);

    // Check individual document.
    fireEvent.click(screen.getByRole("checkbox", { name: /Amendment_2025\.pdf/i }));
    expect(onChange).toHaveBeenCalledWith({
      mode: "documents",
      documentIds: ["d3"],
      tags: [],
    });

    // Toggle tag chip (`2025`).
    fireEvent.click(screen.getByRole("button", { name: "2025" }));
    expect(onChange).toHaveBeenCalledWith({
      mode: "tags",
      documentIds: [],
      tags: ["2025"],
    });

    // Reset Scope.
    rerender(
      <ScopeSelector
        workspaceName="Banking Demo"
        documents={docs5}
        scope={{ mode: "tags", documentIds: [], tags: ["2025"] }}
        onChange={onChange}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Reset Scope/i }));
    expect(onChange).toHaveBeenCalledWith({ mode: "all", documentIds: [], tags: [] });
  });
});

describe("StatusPills", () => {
  afterEach(() => cleanup());

  it("displays live SSE status label and referenced files", () => {
    render(
      <StatusPills
        status={{
          stage: "search_hop",
          label: "Cross-checking Amendment_2025.pdf...",
          doc_count: 3,
          referenced_files: ["Policy_2023.pdf", "Amendment_2025.pdf"],
        }}
      />,
    );

    const statusEl = screen.getByRole("status");
    expect(statusEl).toHaveTextContent("Cross-checking Amendment_2025.pdf...");
    expect(statusEl).toHaveTextContent("Policy_2023.pdf");
    expect(statusEl).toHaveTextContent("Amendment_2025.pdf");
  });
});

describe("Composer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => cleanup());

  it("allows pure Bengali prompt and blocks gibberish/whitespace with exact inline message", () => {
    const onSend = vi.fn();
    render(
      <Composer
        isDemo={true}
        maxPromptChars={1500}
        isStreaming={false}
        disabled={false}
        turnstileMode="off"
        turnstileRequired={false}
        turnstileToken={null}
        onTurnstileToken={vi.fn()}
        onTurnstileError={vi.fn()}
        onSend={onSend}
        onStop={vi.fn()}
      />,
    );

    const input = screen.getByRole("textbox", { name: /Ask a question/i });

    // Whitespace blocked.
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Please enter a clear question about your documents.",
    );
    expect(onSend).not.toHaveBeenCalled();

    // Gibberish punctuation blocked.
    fireEvent.change(input, { target: { value: "!!!" } });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: false });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Please enter a clear question about your documents.",
    );
    expect(onSend).not.toHaveBeenCalled();

    // Shift+Enter does not send.
    const bengali = "বাংলাদেশ ব্যাংকের BRPD-14 অনুযায়ী সুদের হার কত?";
    fireEvent.change(input, { target: { value: bengali } });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();

    // IME composition Enter ignored.
    fireEvent.keyDown(input, { key: "Enter", shiftKey: false, isComposing: true });
    expect(onSend).not.toHaveBeenCalled();

    // Pure Bengali allowed on Enter.
    fireEvent.keyDown(input, { key: "Enter", shiftKey: false });
    expect(onSend).toHaveBeenCalledWith(bengali);
  });

  it("reflects Demo character ceiling and swaps Send for Stop Generation while streaming", () => {
    const onStop = vi.fn();
    const { rerender } = render(
      <Composer
        isDemo={true}
        maxPromptChars={1500}
        isStreaming={false}
        disabled={false}
        turnstileMode="off"
        turnstileRequired={false}
        turnstileToken={null}
        onTurnstileToken={vi.fn()}
        onTurnstileError={vi.fn()}
        onSend={vi.fn()}
        onStop={onStop}
      />,
    );

    expect(screen.getByText("0 / 1,500")).toBeInTheDocument();

    rerender(
      <Composer
        isDemo={true}
        maxPromptChars={1500}
        isStreaming={true}
        disabled={false}
        turnstileMode="off"
        turnstileRequired={false}
        turnstileToken={null}
        onTurnstileToken={vi.fn()}
        onTurnstileError={vi.fn()}
        onSend={vi.fn()}
        onStop={onStop}
      />,
    );

    const stopBtn = screen.getByRole("button", { name: /Stop Generation/i });
    fireEvent.click(stopBtn);
    expect(onStop).toHaveBeenCalledTimes(1);
  });
});

describe("TurnstileGate", () => {
  afterEach(() => cleanup());

  it("mounts dynamic Turnstile widget strictly when optional + required + siteKey provided", async () => {
    const onToken = vi.fn();
    const { rerender } = render(
      <TurnstileGate mode="optional" required={false} siteKey="site-abc" onToken={onToken} />,
    );
    expect(screen.queryByRole("region", { name: "Bot verification" })).toBeNull();

    rerender(
      <TurnstileGate mode="optional" required={true} siteKey="site-abc" onToken={onToken} />,
    );

    const region = screen.getByRole("region", { name: "Bot verification" });
    expect(region).toHaveAttribute("data-turnstile-state", "active");

    await waitFor(() => {
      expect(screen.getByTestId("mock-turnstile-widget")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("mock-turnstile-widget"));
    expect(onToken).toHaveBeenCalledWith("ts-token-verified");
  });
});
