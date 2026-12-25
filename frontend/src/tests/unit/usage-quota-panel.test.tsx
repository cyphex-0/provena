import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { UsageQuotaPanel } from "@/components/settings/usage-quota-panel";

import { mockCatalog, mockUsage } from "./settings-fixtures";

beforeAll(() => {
  if (typeof Element.prototype.scrollIntoView !== "function") {
    Element.prototype.scrollIntoView = () => {};
  }
});

vi.mock("recharts", async () => {
  const actual = await vi.importActual<typeof import("recharts")>("recharts");
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactNode }) => (
      <div style={{ width: 640, height: 240 }}>{children}</div>
    ),
  };
});

afterEach(() => {
  cleanup();
});

describe("UsageQuotaPanel", () => {
  it("renders summary totals, provider-joined breakdown table, and handles window switching", async () => {
    const onWindowChange = vi.fn();

    render(
      <UsageQuotaPanel
        window="7d"
        onWindowChange={onWindowChange}
        usage={mockUsage}
        catalog={mockCatalog}
        isLoading={false}
        isError={false}
        onRetry={vi.fn()}
      />,
    );

    expect(screen.getByText("42")).toBeInTheDocument();
    expect(screen.getByText("24,650")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();

    const table = screen.getByRole("table", { name: "Provider usage breakdown" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent("OpenRouter");
    expect(rows[1]).toHaveTextContent("28");
    expect(rows[1]).toHaveTextContent("Free");
    expect(rows[2]).toHaveTextContent("Groq");
    expect(rows[2]).toHaveTextContent("14");

    fireEvent.click(screen.getByRole("combobox", { name: "Time range" }));
    fireEvent.click(await screen.findByRole("option", { name: "30 days" }));
    expect(onWindowChange).toHaveBeenCalledWith("30d");
  });

  it("renders explicit loading, error, and empty states", () => {
    const onRetry = vi.fn();

    const { rerender } = render(
      <UsageQuotaPanel
        window="7d"
        onWindowChange={vi.fn()}
        usage={null}
        catalog={mockCatalog}
        isLoading
        isError={false}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByLabelText("Loading usage metrics")).toBeInTheDocument();

    rerender(
      <UsageQuotaPanel
        window="7d"
        onWindowChange={vi.fn()}
        usage={null}
        catalog={mockCatalog}
        isLoading={false}
        isError
        onRetry={onRetry}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry Usage" }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    rerender(
      <UsageQuotaPanel
        window="7d"
        onWindowChange={vi.fn()}
        usage={{
          window: "7d",
          totals: {
            requests: 0,
            input_tokens: 0,
            output_tokens: 0,
            failover_count: 0,
            estimated_cost_usd: 0,
          },
          by_provider: [],
        }}
        catalog={mockCatalog}
        isLoading={false}
        isError={false}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByText("No usage recorded yet")).toBeInTheDocument();
  });
});
