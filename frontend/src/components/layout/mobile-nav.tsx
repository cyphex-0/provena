"use client";

import { X } from "lucide-react";
import { usePathname } from "next/navigation";
import { useEffect } from "react";

import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from "@/components/ui/sheet";

import { SidebarRailContent } from "./sidebar-rail";
import { useWorkbenchShell } from "./workbench-context";

/**
 * Accessible Sheet navigation drawer rendered below `1024px` (`lg:hidden`),
 * sharing the exact `SidebarRailContent` composition as the desktop rail.
 */
export function MobileNav() {
  const pathname = usePathname();
  const { state, actions } = useWorkbenchShell();

  useEffect(() => {
    actions.setMobileNavOpen(false);
    // Close drawer cleanly whenever route navigation completes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathname]);

  return (
    <Sheet open={state.mobileNavOpen} onOpenChange={actions.setMobileNavOpen}>
      <SheetContent
        side="left"
        showCloseButton={false}
        className="border-surface-rail-border bg-surface-rail text-surface-rail-foreground w-[min(19rem,88vw)] max-w-none gap-0 border-r p-0"
      >
        <SheetTitle className="sr-only">Workspace navigation</SheetTitle>
        <SheetDescription className="sr-only">
          Switch workspaces, navigate Provena tools, and manage conversation history.
        </SheetDescription>

        <SheetClose
          aria-label="Close navigation menu"
          className="text-surface-rail-muted hover:bg-surface-rail-accent hover:text-surface-rail-foreground focus-visible:ring-ring absolute top-2.5 right-2.5 z-10 inline-flex size-8 cursor-pointer items-center justify-center rounded-md transition-colors outline-none focus-visible:ring-2"
        >
          <X className="size-4" aria-hidden="true" />
          <span className="sr-only">Close</span>
        </SheetClose>

        <SidebarRailContent
          collapsed={false}
          onNavigate={() => actions.setMobileNavOpen(false)}
          showCollapseFooter={false}
        />
      </SheetContent>
    </Sheet>
  );
}
