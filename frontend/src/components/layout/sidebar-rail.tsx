"use client";

import { Compass, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import Link from "next/link";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { ChatHistoryList } from "./chat-history-list";
import { PrimaryNav } from "./primary-nav";
import { useWorkbenchShell } from "./workbench-context";
import { WorkspaceSwitcher } from "./workspace-switcher";

export interface SidebarRailContentProps {
  collapsed?: boolean;
  onNavigate?: () => void;
  showCollapseFooter?: boolean;
}

export function SidebarRailContent({
  collapsed = false,
  onNavigate,
  showCollapseFooter = false,
}: SidebarRailContentProps) {
  const { actions } = useWorkbenchShell();

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div
        className={cn(
          "flex h-13 shrink-0 items-center",
          collapsed ? "justify-center px-2" : "justify-between px-3.5",
        )}
      >
        <Link
          href="/"
          onClick={onNavigate}
          aria-label="Provena home"
          className="text-surface-rail-foreground focus-visible:ring-ring flex items-center gap-2 rounded-md outline-none focus-visible:ring-2"
        >
          <span className="border-surface-rail-border bg-surface-rail-accent flex size-7 shrink-0 items-center justify-center rounded-md border">
            <Compass className="size-4" aria-hidden="true" />
          </span>
          {collapsed ? null : <span className="text-sm font-semibold tracking-tight">Provena</span>}
        </Link>
      </div>

      <div className="pb-2">
        <WorkspaceSwitcher collapsed={collapsed} onWorkspaceSelected={onNavigate} />
      </div>

      <div className="border-surface-rail-border mx-3 border-t" />

      <div className="py-2">
        <PrimaryNav collapsed={collapsed} onNavigate={onNavigate} />
      </div>

      <div className="border-surface-rail-border mx-3 border-t" />

      <div className="flex min-h-0 flex-1 flex-col pt-2.5">
        <ChatHistoryList collapsed={collapsed} onNavigate={onNavigate} />
      </div>

      {showCollapseFooter ? (
        <div className="border-surface-rail-border flex shrink-0 items-center justify-between border-t px-2 py-2">
          {collapsed ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  onClick={actions.toggleSidebar}
                  aria-label="Expand sidebar"
                  aria-expanded={false}
                  className="text-surface-rail-muted hover:bg-surface-rail-accent hover:text-surface-rail-foreground focus-visible:ring-ring mx-auto flex size-8 cursor-pointer items-center justify-center rounded-md transition-colors outline-none focus-visible:ring-2"
                >
                  <PanelLeftOpen className="size-4" aria-hidden="true" />
                </button>
              </TooltipTrigger>
              <TooltipContent side="right" sideOffset={10}>
                Expand sidebar (Ctrl/Cmd + B)
              </TooltipContent>
            </Tooltip>
          ) : (
            <>
              <span className="text-surface-rail-muted px-1.5 text-xs">
                <kbd className="border-surface-rail-border bg-surface-rail-accent/60 rounded border px-1.5 py-0.5 font-mono text-[11px]">
                  Ctrl/Cmd+B
                </kbd>{" "}
                Toggle
              </span>
              <button
                type="button"
                onClick={actions.toggleSidebar}
                aria-label="Collapse sidebar"
                aria-expanded={true}
                className="text-surface-rail-muted hover:bg-surface-rail-accent hover:text-surface-rail-foreground focus-visible:ring-ring inline-flex size-8 cursor-pointer items-center justify-center rounded-md transition-colors outline-none focus-visible:ring-2"
              >
                <PanelLeftClose className="size-4" aria-hidden="true" />
              </button>
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}

export function SidebarRail() {
  const { state } = useWorkbenchShell();

  return (
    <aside
      aria-label="Workspace sidebar"
      data-collapsed={state.sidebarCollapsed ? "true" : "false"}
      className={cn(
        "border-surface-rail-border bg-surface-rail text-surface-rail-foreground hidden h-full shrink-0 flex-col border-r transition-[width] duration-200 ease-[var(--ease-out-expo)] lg:flex",
        state.sidebarCollapsed ? "w-16" : "w-64",
      )}
    >
      <SidebarRailContent collapsed={state.sidebarCollapsed} showCollapseFooter />
    </aside>
  );
}
