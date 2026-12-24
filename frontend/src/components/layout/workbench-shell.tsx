"use client";

import { useEffect, type ReactNode } from "react";

import { AuthModal } from "./auth-modal";
import { ConnectionBanner } from "./connection-banner";
import { MobileNav } from "./mobile-nav";
import { isEditableTarget } from "./nav-items";
import { PrivacyBanner } from "./privacy-banner";
import { SidebarRail } from "./sidebar-rail";
import { WorkbenchShellProvider, useWorkbenchShell } from "./workbench-context";
import { WorkbenchHeader } from "./workbench-header";

function WorkbenchKeyboardShortcuts() {
  const { state, actions } = useWorkbenchShell();

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.altKey || event.shiftKey) {
        return;
      }
      if (!(event.metaKey || event.ctrlKey)) {
        return;
      }
      if (event.key.toLowerCase() !== "b") {
        return;
      }
      if (isEditableTarget(event.target) || isEditableTarget(document.activeElement)) {
        return;
      }

      event.preventDefault();
      const isDesktop =
        typeof window.matchMedia === "function"
          ? window.matchMedia("(min-width: 1024px)").matches
          : true;

      if (isDesktop) {
        actions.toggleSidebar();
      } else {
        actions.setMobileNavOpen(!state.mobileNavOpen);
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [actions, state.mobileNavOpen]);

  return null;
}

export interface WorkbenchShellProps {
  children: ReactNode;
  slowRequestThresholdMs?: number;
}

export function WorkbenchShell({ children, slowRequestThresholdMs }: WorkbenchShellProps) {
  return (
    <WorkbenchShellProvider slowRequestThresholdMs={slowRequestThresholdMs}>
      <WorkbenchKeyboardShortcuts />
      <div className="bg-background text-foreground flex h-dvh w-full overflow-hidden">
        <SidebarRail />
        <MobileNav />

        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <WorkbenchHeader />
          <ConnectionBanner />
          <PrivacyBanner />
          <main id="workbench-main" className="min-h-0 flex-1 overflow-y-auto">
            {children}
          </main>
        </div>
      </div>
      <AuthModal />
    </WorkbenchShellProvider>
  );
}
