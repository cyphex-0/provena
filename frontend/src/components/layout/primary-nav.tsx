"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { buildHrefWithWorkspace, isNavItemActive, PRIMARY_NAV_ITEMS } from "./nav-items";
import { useWorkbenchShell } from "./workbench-context";

export interface PrimaryNavProps {
  collapsed?: boolean;
  onNavigate?: () => void;
}

export function PrimaryNav({ collapsed = false, onNavigate }: PrimaryNavProps) {
  const pathname = usePathname();
  const { state } = useWorkbenchShell();

  return (
    <nav aria-label="Primary navigation" className="flex flex-col gap-1 px-2">
      {PRIMARY_NAV_ITEMS.map((item) => {
        const active = isNavItemActive(pathname, item.href);
        const Icon = item.icon;
        const href = buildHrefWithWorkspace(item.href, state.activeWorkspaceId);

        const linkEl = (
          <Link
            href={href}
            aria-current={active ? "page" : undefined}
            aria-label={collapsed ? item.label : undefined}
            onClick={onNavigate}
            className={cn(
              "group flex h-9 items-center rounded-lg text-sm transition-colors duration-150 ease-[var(--ease-out-expo)] outline-none focus-visible:ring-2 focus-visible:ring-ring",
              collapsed ? "justify-center px-0" : "gap-2.5 px-2.5",
              active
                ? "bg-surface-rail-accent text-surface-rail-foreground font-medium"
                : "text-surface-rail-muted hover:bg-surface-rail-accent/60 hover:text-surface-rail-foreground",
            )}
          >
            <Icon className="size-4 shrink-0" aria-hidden="true" />
            {collapsed ? null : <span className="truncate">{item.label}</span>}
          </Link>
        );

        if (!collapsed) {
          return <div key={item.id}>{linkEl}</div>;
        }

        return (
          <Tooltip key={item.id}>
            <TooltipTrigger asChild>{linkEl}</TooltipTrigger>
            <TooltipContent side="right" sideOffset={10}>
              {item.label}
            </TooltipContent>
          </Tooltip>
        );
      })}
    </nav>
  );
}
