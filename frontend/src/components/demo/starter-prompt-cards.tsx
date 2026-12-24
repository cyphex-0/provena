"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";

import type { DemoOverviewResponse } from "@/lib/api/endpoints/demo";
import { useUiStore } from "@/lib/state/ui-store";
import { cn } from "@/lib/utils";

import { DemoBadge, StarterCacheBadge } from "./demo-badge";

export type DemoStarterPrompt = DemoOverviewResponse["starter_prompts"][number];

export interface StarterPromptCardsProps {
  workspaceId: string;
  prompts: readonly DemoStarterPrompt[];
  onSelectStarter?: (prompt: DemoStarterPrompt) => void;
  className?: string;
}

/**
 * Builds the canonical P23 -> P24 starter-prompt handoff route.
 * Maps to `starter_prompt_id` inside `/chat` (`POST /api/v1/conversations/{id}/query`).
 */
export function buildStarterPromptHref(workspaceId: string, starterId: string): string {
  const params = new URLSearchParams();
  params.set("workspace", workspaceId);
  params.set("starter", starterId);
  return `/chat?${params.toString()}`;
}

export function StarterPromptCards({
  workspaceId,
  prompts,
  onSelectStarter,
  className,
}: StarterPromptCardsProps) {
  if (prompts.length === 0) {
    return (
      <div
        role="status"
        className={cn(
          "border-border bg-surface-subtle/50 text-muted-foreground rounded-xl border px-5 py-6 text-sm",
          className,
        )}
      >
        No starter prompts are available yet. Open the Demo workspace in Chat to ask a question
        directly.
      </div>
    );
  }

  const handleSelect = (prompt: DemoStarterPrompt) => {
    const ui = useUiStore.getState();
    ui.setActiveWorkspaceId(workspaceId);
    ui.setActiveConversationId(null);
    ui.setPendingStarterPrompt({
      workspaceId,
      starterId: prompt.id,
      promptText: prompt.prompt,
      badgeType: prompt.badge_type,
      isCached: prompt.is_cached,
    });
    onSelectStarter?.(prompt);
  };

  return (
    <ul className={cn("flex flex-col gap-3", className)}>
      {prompts.map((prompt) => {
        const href = buildStarterPromptHref(workspaceId, prompt.id);

        return (
          <li key={prompt.id} className="min-w-0">
            <Link
              href={href}
              onClick={() => handleSelect(prompt)}
              className="group border-border bg-card hover:border-border-strong hover:bg-surface-subtle/50 focus-visible:ring-ring/35 focus-visible:border-ring flex flex-col gap-3 rounded-xl border p-5 transition-[background-color,border-color] duration-150 ease-[var(--ease-out-expo)] outline-none focus-visible:ring-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <DemoBadge badgeType={prompt.badge_type} />
                <StarterCacheBadge isCached={prompt.is_cached} />
              </div>

              <div className="min-w-0 space-y-1.5">
                <h3 className="text-foreground text-base leading-snug font-semibold tracking-tight">
                  {prompt.title}
                </h3>
                <p className="text-muted-foreground max-w-[68ch] text-sm leading-relaxed">
                  {prompt.prompt}
                </p>
              </div>

              <div className="text-primary flex items-center gap-1.5 pt-0.5 text-sm font-medium">
                <span>Run in Chat Workbench</span>
                <ArrowRight
                  className="size-4 shrink-0 transition-transform duration-150 ease-[var(--ease-out-expo)] group-hover:translate-x-0.5"
                  aria-hidden="true"
                />
              </div>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
