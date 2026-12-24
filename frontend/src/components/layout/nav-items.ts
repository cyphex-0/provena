import {
  BarChart3,
  Files,
  MessageSquareText,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";

import { ApiError, isAbortError } from "@/lib/api/errors";

export interface PrimaryNavItem {
  id: "chat" | "documents" | "evals" | "settings";
  label: string;
  href: string;
  icon: LucideIcon;
}

export const PRIMARY_NAV_ITEMS: readonly PrimaryNavItem[] = [
  {
    id: "chat",
    label: "Chat Workbench",
    href: "/chat",
    icon: MessageSquareText,
  },
  {
    id: "documents",
    label: "Document Library",
    href: "/documents",
    icon: Files,
  },
  {
    id: "evals",
    label: "Eval Dashboard",
    href: "/evals",
    icon: BarChart3,
  },
  {
    id: "settings",
    label: "Provider Settings",
    href: "/settings",
    icon: SlidersHorizontal,
  },
] as const;

export const DEFAULT_FREE_TIER_PRIVACY_NOTICE =
  "Free-tier AI providers may log or retain prompts for abuse monitoring or model improvement. Avoid submitting sensitive data or configure your own API key in Provider Settings.";

export function isNavItemActive(pathname: string, href: string): boolean {
  if (pathname === href) {
    return true;
  }
  return pathname.startsWith(`${href}/`);
}

export function buildHrefWithWorkspace(href: string, workspaceId: string | null): string {
  if (!workspaceId) {
    return href;
  }
  const params = new URLSearchParams();
  params.set("workspace", workspaceId);
  return `${href}?${params.toString()}`;
}

export function formatDocCount(count: number): string {
  const safe = Number.isFinite(count) && count >= 0 ? Math.floor(count) : 0;
  return safe === 1 ? "1 doc" : `${safe} docs`;
}

/**
 * Returns `true` when a keyboard event originates from an editable control so global
 * shortcuts such as `Cmd/Ctrl + B` never interfere with typing or text selection.
 */
export function isEditableTarget(target: EventTarget | null): boolean {
  if (!target || typeof target !== "object") {
    return false;
  }
  const candidate = target as Partial<HTMLElement>;
  const tagName = typeof candidate.tagName === "string" ? candidate.tagName.toUpperCase() : "";

  if (tagName === "INPUT" || tagName === "TEXTAREA" || tagName === "SELECT") {
    return true;
  }
  if (candidate.isContentEditable === true) {
    return true;
  }
  if (typeof candidate.getAttribute === "function") {
    const contentEditable = candidate.getAttribute("contenteditable");
    if (
      contentEditable === "" ||
      contentEditable === "true" ||
      contentEditable === "plaintext-only"
    ) {
      return true;
    }
  }
  if (typeof candidate.closest === "function") {
    const editableAncestor = candidate.closest(
      'input, textarea, select, [contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"]',
    );
    if (editableAncestor !== null) {
      return true;
    }
  }
  return false;
}

export function isConnectionError(error: unknown): boolean {
  if (!error || isAbortError(error)) {
    return false;
  }
  if (error instanceof ApiError) {
    return (
      error.code === "PROVIDER_TIMEOUT" ||
      error.status === 502 ||
      error.status === 503 ||
      error.status === 504
    );
  }
  // Network/CORS/cold-start transport failures surface as `TypeError` from `fetch()`.
  return error instanceof TypeError || error instanceof Error;
}

export function resolveRouteTitle(pathname: string): string {
  if (pathname.startsWith("/documents/")) {
    return "Document Inspector";
  }
  const match = PRIMARY_NAV_ITEMS.find((item) => isNavItemActive(pathname, item.href));
  return match ? match.label : "Workbench";
}

export function isDocumentDetailRoute(pathname: string): boolean {
  return pathname.startsWith("/documents/") && pathname.length > "/documents/".length;
}
