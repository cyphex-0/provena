import {
  Activity,
  Archive,
  FileCode,
  FileSearch,
  FileSpreadsheet,
  FileText,
  GitCompareArrows,
  Image as ImageIcon,
  Layers,
  ScanText,
  ShieldAlert,
  Table2,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

type BadgeVariant = "crossChecked" | "conflict" | "notFound" | "outline";

interface StarterBadgeMeta {
  variant: BadgeVariant;
  icon: LucideIcon;
}

function resolveStarterBadgeMeta(badgeType: string): StarterBadgeMeta {
  const normalized = badgeType.toLowerCase();
  if (normalized.includes("cross-check") || normalized.includes("conflict")) {
    return { variant: "conflict", icon: GitCompareArrows };
  }
  if (
    normalized.includes("unanswerable") ||
    normalized.includes("trap") ||
    normalized.includes("hallucination")
  ) {
    return { variant: "notFound", icon: ShieldAlert };
  }
  if (
    normalized.includes("lookup") ||
    normalized.includes("table") ||
    normalized.includes("exact")
  ) {
    return { variant: "crossChecked", icon: Table2 };
  }
  return { variant: "outline", icon: FileSearch };
}

export interface DemoBadgeProps {
  badgeType: string;
  className?: string;
}

export function DemoBadge({ badgeType, className }: DemoBadgeProps) {
  const { variant, icon: Icon } = resolveStarterBadgeMeta(badgeType);

  return (
    <Badge variant={variant} className={cn("max-w-full", className)}>
      <Icon className="shrink-0" aria-hidden="true" />
      <span className="truncate">{badgeType}</span>
    </Badge>
  );
}

export interface StarterCacheBadgeProps {
  isCached: boolean;
  className?: string;
}

export function StarterCacheBadge({ isCached, className }: StarterCacheBadgeProps) {
  if (isCached) {
    return (
      <Badge variant="secondary" className={cn("shrink-0", className)}>
        <Archive aria-hidden="true" />
        <span>Cached Snapshot</span>
      </Badge>
    );
  }

  return (
    <Badge variant="outline" className={cn("shrink-0", className)}>
      <Activity aria-hidden="true" />
      <span>Live Run</span>
    </Badge>
  );
}

interface DocTypeMeta {
  label: string;
  icon: LucideIcon;
}

function resolveDocTypeMeta(docType: string): DocTypeMeta {
  const normalized = docType.trim().toLowerCase();
  switch (normalized) {
    case "digital":
      return { label: "Digital", icon: FileText };
    case "scanned":
      return { label: "Scanned", icon: ScanText };
    case "mixed":
      return { label: "Mixed", icon: Layers };
    case "image":
      return { label: "Image", icon: ImageIcon };
    case "markdown":
    case "md":
      return { label: "Markdown", icon: FileCode };
    case "text":
    case "txt":
      return { label: "Text", icon: FileText };
    case "csv":
      return { label: "CSV", icon: FileSpreadsheet };
    default: {
      const humanized = normalized
        ? normalized
            .split(/[_\s-]+/)
            .filter(Boolean)
            .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
            .join(" ")
        : "Document";
      return { label: humanized, icon: FileText };
    }
  }
}

export interface DocTypeBadgeProps {
  docType: string;
  className?: string;
}

export function DocTypeBadge({ docType, className }: DocTypeBadgeProps) {
  const { label, icon: Icon } = resolveDocTypeMeta(docType);

  return (
    <Badge variant="outline" className={cn("shrink-0", className)}>
      <Icon aria-hidden="true" />
      <span>{label}</span>
    </Badge>
  );
}
