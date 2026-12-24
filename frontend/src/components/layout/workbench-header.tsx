"use client";

import {
  Loader2,
  Lock,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  RotateCcw,
  Sun,
  UserCheck,
} from "lucide-react";
import { useTheme } from "next-themes";
import { usePathname } from "next/navigation";
import { useSyncExternalStore } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

import { resolveRouteTitle } from "./nav-items";
import { useWorkbenchShell } from "./workbench-context";

const emptySubscribe = () => () => {};

export function WorkbenchHeader() {
  const pathname = usePathname();
  const { resolvedTheme, setTheme } = useTheme();
  const { state, actions, meta } = useWorkbenchShell();
  const mounted = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false,
  );

  const isDark = mounted && resolvedTheme === "dark";
  const routeTitle = resolveRouteTitle(pathname);
  const signedInEmail = !state.isAnonymous ? (state.me?.email ?? null) : null;

  return (
    <header className="border-border bg-card flex h-13 shrink-0 items-center justify-between gap-2 border-b px-3 sm:px-4">
      <div className="flex min-w-0 items-center gap-2">
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          onClick={() => actions.setMobileNavOpen(true)}
          aria-label="Open navigation menu"
          className="lg:hidden"
        >
          <Menu className="size-4" aria-hidden="true" />
        </Button>

        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={actions.toggleSidebar}
              aria-label={state.sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              aria-expanded={!state.sidebarCollapsed}
              className="hidden lg:inline-flex"
            >
              {state.sidebarCollapsed ? (
                <PanelLeftOpen className="size-4" aria-hidden="true" />
              ) : (
                <PanelLeftClose className="size-4" aria-hidden="true" />
              )}
            </Button>
          </TooltipTrigger>
          <TooltipContent side="bottom">
            {state.sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"} (Ctrl/Cmd + B)
          </TooltipContent>
        </Tooltip>

        <div className="flex min-w-0 items-center gap-2">
          <span className="text-foreground truncate text-sm font-semibold tracking-tight">
            {routeTitle}
          </span>
          {state.activeWorkspace ? (
            <span className="text-muted-foreground hidden truncate text-xs sm:inline">
              {state.activeWorkspace.name}
            </span>
          ) : null}
          {meta.isDemoActive ? (
            <Badge variant="medium" className="hidden sm:inline-flex">
              <Lock className="size-3" aria-hidden="true" />
              Read-Only Sample
            </Badge>
          ) : null}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={() => setTheme(isDark ? "light" : "dark")}
              aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
            >
              {isDark ? (
                <Sun className="size-4" aria-hidden="true" />
              ) : (
                <Moon className="size-4" aria-hidden="true" />
              )}
            </Button>
          </TooltipTrigger>
          <TooltipContent side="bottom">{isDark ? "Light mode" : "Dark mode"}</TooltipContent>
        </Tooltip>

        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={state.isResettingSession}
              onClick={() => void actions.resetSession()}
              className="text-muted-foreground hover:text-foreground h-8 px-2 text-xs"
              aria-label="Reset / Clear Session"
            >
              {state.isResettingSession ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <RotateCcw className="size-3.5" aria-hidden="true" />
              )}
              <span className="hidden md:inline">Reset / Clear Session</span>
            </Button>
          </TooltipTrigger>
          <TooltipContent side="bottom">
            Logs out best-effort and clears the local session token across tabs
          </TooltipContent>
        </Tooltip>

        {signedInEmail ? (
          <div className="border-border bg-surface-subtle text-foreground inline-flex h-8 max-w-44 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium">
            <UserCheck className="text-status-high-fg size-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">{signedInEmail}</span>
          </div>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => actions.openAuthModal("register")}
            className="h-8 px-2.5 text-xs"
          >
            <span className="sm:hidden">Sign In</span>
            <span className="hidden sm:inline">Save Progress / Sign In</span>
          </Button>
        )}
      </div>
    </header>
  );
}
