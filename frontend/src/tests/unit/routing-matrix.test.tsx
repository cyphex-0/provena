import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { ReindexWarningBanner } from "@/components/settings/reindex-warning-banner";
import { RoutingMatrix } from "@/components/settings/routing-matrix";
import type { WorkspaceSummary } from "@/lib/api/endpoints/workspaces";

import { createMockSettings, mockCatalog } from "./settings-fixtures";

beforeAll(() => {
  if (typeof Element.prototype.scrollIntoView !== "function") {
    Element.prototype.scrollIntoView = () => {};
  }
});

afterEach(() => {
  cleanup();
});

function makeWorkspace(overrides?: Partial<WorkspaceSummary>): WorkspaceSummary {
  return {
    id: "ws-user-1",
    name: "Compliance Review",
    description: null,
    is_demo: false,
    document_count: 4,
    ready_document_count: 4,
    embedding_profile_id: "prof-1",
    reindex_required: true,
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    ...overrides,
  };
}

describe("RoutingMatrix & ReindexWarningBanner", () => {
  it("renders all 3 core roles and 3 optional roles with catalog-driven tight-TPM warning", () => {
    render(
      <RoutingMatrix
        catalog={mockCatalog}
        routingMatrix={createMockSettings().routing_matrix}
        isSaving={false}
        onSaveRouting={vi.fn()}
      />,
    );

    expect(screen.getByText("Vision / Scanned Parser")).toBeInTheDocument();
    expect(screen.getByText("Fast Agent Router & Grader")).toBeInTheDocument();
    expect(screen.getByText("Final Answer Synthesizer")).toBeInTheDocument();
    expect(screen.getByText("Embedding Model")).toBeInTheDocument();
    expect(screen.getByText("Reranker")).toBeInTheDocument();
    expect(screen.getByText("Eval Judge")).toBeInTheDocument();

    expect(screen.getByText(/Tight TPM limit \(8K TPM\)/i)).toBeInTheDocument();
    expect(screen.getByText(/1024-dim/)).toBeInTheDocument();
  });

  it("shows inline warning when switching embedding model and submits changed assignments only", async () => {
    const onSaveRouting = vi.fn().mockResolvedValue({
      routing_matrix: createMockSettings().routing_matrix,
      reindex_required: true,
      affected_workspace_ids: ["ws-user-1"],
    });

    render(
      <RoutingMatrix
        catalog={mockCatalog}
        routingMatrix={createMockSettings().routing_matrix}
        isSaving={false}
        onSaveRouting={onSaveRouting}
      />,
    );

    fireEvent.click(screen.getByRole("combobox", { name: "Embedding Model" }));
    fireEvent.click(
      await screen.findByRole("option", { name: /Google Studio · test-embed\/mrl-768/i }),
    );

    expect(
      await screen.findByText(/Switching embedding spaces requires re-indexing/i),
    ).toBeInTheDocument();
    expect(screen.getByText("1 unsaved role change.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save Routing" }));
    await waitFor(() => {
      expect(onSaveRouting).toHaveBeenCalledWith([
        {
          role: "embedding",
          provider_id: "google",
          model_id: "test-embed/mrl-768",
        },
      ]);
    });
  });

  it("reverts unsaved role edits cleanly", async () => {
    render(
      <RoutingMatrix
        catalog={mockCatalog}
        routingMatrix={createMockSettings().routing_matrix}
        isSaving={false}
        onSaveRouting={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("combobox", { name: "Reranker" }));
    fireEvent.click(
      await screen.findByRole("option", { name: /Rerank Studio · test-rerank\/cross-v1/i }),
    );
    expect(screen.getByText("1 unsaved role change.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Revert" }));
    expect(screen.getByText("All routing assignments match saved configuration.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Save Routing" })).toBeDisabled();
  });

  it("renders ReindexWarningBanner for affected non-demo workspaces and triggers re-index", () => {
    const onReindex = vi.fn();

    render(
      <ReindexWarningBanner
        affectedWorkspaces={[makeWorkspace()]}
        reindexingIds={new Set()}
        onReindexWorkspace={onReindex}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("Re-index Workspace Required");
    expect(screen.getByText("Compliance Review")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open Document Library/i })).toHaveAttribute(
      "href",
      "/documents?workspace=ws-user-1",
    );

    fireEvent.click(screen.getByRole("button", { name: "Re-index Workspace" }));
    expect(onReindex).toHaveBeenCalledWith("ws-user-1");
  });

  it("hides ReindexWarningBanner when no workspace requires re-indexing", () => {
    const { container } = render(
      <ReindexWarningBanner
        affectedWorkspaces={[]}
        justSwitched={false}
        reindexingIds={new Set()}
        onReindexWorkspace={vi.fn()}
      />,
    );
    expect(container.firstChild).toBeNull();
  });
});
