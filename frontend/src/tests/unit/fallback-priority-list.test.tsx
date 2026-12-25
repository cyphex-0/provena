import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FallbackPriorityList } from "@/components/settings/fallback-priority-list";

import { createMockSettings, mockCatalog } from "./settings-fixtures";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("FallbackPriorityList", () => {
  it("reorders with keyboard arrow buttons, toggles enabled state, and saves payload", async () => {
    const onSaveOrder = vi.fn().mockResolvedValue(undefined);

    render(
      <FallbackPriorityList
        catalog={mockCatalog}
        fallbackPriorities={createMockSettings().fallback_priorities}
        cooldowns={[]}
        isSaving={false}
        onSaveOrder={onSaveOrder}
      />,
    );

    const list = screen.getByRole("list", { name: "LLM & Router fallback priority order" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("test-synth/long-context:free");
    expect(rows[1]).toHaveTextContent("test-fast/router-compact");

    expect(
      screen.getByRole("button", { name: "Move test-synth/long-context:free up" }),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move test-byok/pro-model down" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Move test-fast/router-compact up" }));
    const reorderedRows = within(list).getAllByRole("listitem");
    expect(reorderedRows[0]).toHaveTextContent("test-fast/router-compact");
    expect(reorderedRows[1]).toHaveTextContent("test-synth/long-context:free");

    expect(
      screen.getByText(/Moved test-fast\/router-compact to position 1 of 3/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("switch", { name: "Enable fallback test-byok/pro-model" }));
    fireEvent.click(screen.getByRole("button", { name: "Save Order" }));

    await waitFor(() => {
      expect(onSaveOrder).toHaveBeenCalledWith("llm", [
        {
          provider_id: "groq",
          model_id: "test-fast/router-compact",
          priority_order: 0,
          is_enabled: true,
        },
        {
          provider_id: "openrouter",
          model_id: "test-synth/long-context:free",
          priority_order: 1,
          is_enabled: true,
        },
        {
          provider_id: "openai",
          model_id: "test-byok/pro-model",
          priority_order: 2,
          is_enabled: true,
        },
      ]);
    });
  });

  it("displays live cooldown countdown badge and clears timer cleanly once expired", () => {
    vi.useFakeTimers();
    const baseTime = new Date("2026-12-25T10:00:00Z").getTime();
    vi.setSystemTime(baseTime);
    const clearIntervalSpy = vi.spyOn(window, "clearInterval");

    render(
      <FallbackPriorityList
        catalog={mockCatalog}
        fallbackPriorities={createMockSettings().fallback_priorities}
        cooldowns={[
          {
            provider_id: "groq",
            model_id: "test-fast/router-compact",
            scope_key: "system",
            failure_count: 2,
            cooldown_until: new Date(baseTime + 3_000).toISOString(),
            last_error_code: "RATE_LIMITED",
          },
        ]}
        isSaving={false}
        onSaveOrder={vi.fn()}
      />,
    );

    expect(screen.getByText("Cooldown 3s")).toBeInTheDocument();
    expect(screen.getByText(/2 failures · RATE_LIMITED/i)).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(1_000);
    });
    expect(screen.getByText("Cooldown 2s")).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(2_000);
    });
    expect(screen.queryByText(/Cooldown /)).not.toBeInTheDocument();
    expect(clearIntervalSpy).toHaveBeenCalled();

    clearIntervalSpy.mockRestore();
  });

  it("shows empty state for a role group with no configured fallback models", async () => {
    render(
      <FallbackPriorityList
        catalog={mockCatalog}
        fallbackPriorities={createMockSettings().fallback_priorities}
        cooldowns={[]}
        isSaving={false}
        onSaveOrder={vi.fn()}
      />,
    );

    const embTab = screen.getByRole("tab", { name: "Embeddings" });
    fireEvent.mouseDown(embTab);
    fireEvent.click(embTab);
    expect(await screen.findByText("No fallback models configured")).toBeInTheDocument();
  });
});
