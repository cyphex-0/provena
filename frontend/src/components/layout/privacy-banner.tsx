"use client";

import { ChevronDown, ChevronUp, Info } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { buildHrefWithWorkspace, DEFAULT_FREE_TIER_PRIVACY_NOTICE } from "./nav-items";
import { useWorkbenchShell } from "./workbench-context";

/**
 * Slim free-tier provider logging disclosure strip. Collapses into a subtle
 * `Privacy notice` chip instead of disappearing permanently so the disclosure
 * remains one click away.
 */
export function PrivacyBanner() {
  const { state, meta } = useWorkbenchShell();
  const [collapsed, setCollapsed] = useState(false);
  const [expandedDetails, setExpandedDetails] = useState(false);

  const notices =
    meta.privacyNotices.length > 0 ? meta.privacyNotices : [DEFAULT_FREE_TIER_PRIVACY_NOTICE];
  const primaryNotice = notices[0] ?? DEFAULT_FREE_TIER_PRIVACY_NOTICE;
  const extraNotices = notices.slice(1);
  const settingsHref = buildHrefWithWorkspace("/settings", state.activeWorkspaceId);

  if (collapsed) {
    return (
      <div className="border-border bg-surface-subtle/50 flex items-center justify-end border-b px-4 py-1">
        <button
          type="button"
          onClick={() => setCollapsed(false)}
          aria-expanded={false}
          aria-label="Show privacy notice"
          className="border-border bg-card text-muted-foreground hover:text-foreground hover:border-border-strong focus-visible:ring-ring inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors outline-none focus-visible:ring-2"
        >
          <Info className="size-3 shrink-0" aria-hidden="true" />
          <span>Privacy notice</span>
        </button>
      </div>
    );
  }

  return (
    <div
      role="region"
      aria-label="Free-tier privacy notice"
      className="border-border bg-surface-subtle/75 border-b px-4 py-2"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <div className="text-muted-foreground flex min-w-0 flex-1 items-start gap-2 text-xs leading-relaxed">
          <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <p className="min-w-0">
            <span>{primaryNotice}</span>{" "}
            <Link
              href={settingsHref}
              className="text-foreground hover:text-primary font-medium underline underline-offset-2"
            >
              BYOK settings
            </Link>
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {extraNotices.length > 0 ? (
            <button
              type="button"
              onClick={() => setExpandedDetails((prev) => !prev)}
              aria-expanded={expandedDetails}
              className="text-muted-foreground hover:text-foreground focus-visible:ring-ring inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium transition-colors outline-none focus-visible:ring-2"
            >
              <span>{expandedDetails ? "Less" : "Details"}</span>
              {expandedDetails ? (
                <ChevronUp className="size-3" aria-hidden="true" />
              ) : (
                <ChevronDown className="size-3" aria-hidden="true" />
              )}
            </button>
          ) : null}

          <button
            type="button"
            onClick={() => setCollapsed(true)}
            aria-expanded={true}
            aria-label="Collapse privacy notice"
            className="border-border bg-card text-muted-foreground hover:text-foreground hover:border-border-strong focus-visible:ring-ring inline-flex cursor-pointer items-center rounded-full border px-2 py-0.5 text-xs font-medium transition-colors outline-none focus-visible:ring-2"
          >
            Hide
          </button>
        </div>
      </div>

      {expandedDetails && extraNotices.length > 0 ? (
        <ul className="text-muted-foreground mt-1.5 space-y-1 pl-5 text-xs leading-relaxed">
          {extraNotices.map((item) => (
            <li key={item} className="list-disc">
              {item}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
