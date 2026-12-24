"use client";

import * as React from "react";
import { CircleCheck, Info, Loader2, OctagonX, TriangleAlert } from "lucide-react";
import { useTheme } from "next-themes";
import { Toaster as Sonner, type ToasterProps } from "sonner";

function Toaster({ ...props }: ToasterProps) {
  const { resolvedTheme } = useTheme();
  const theme = resolvedTheme === "dark" ? "dark" : "light";

  return (
    <Sonner
      theme={theme}
      className="toaster group"
      icons={{
        success: <CircleCheck className="text-status-high-fg size-4" aria-hidden="true" />,
        info: <Info className="text-status-crosscheck-fg size-4" aria-hidden="true" />,
        warning: <TriangleAlert className="text-status-medium-fg size-4" aria-hidden="true" />,
        error: <OctagonX className="text-status-unresolved-fg size-4" aria-hidden="true" />,
        loading: (
          <Loader2 className="text-muted-foreground size-4 animate-spin" aria-hidden="true" />
        ),
      }}
      toastOptions={{
        classNames: {
          toast:
            "bg-popover text-popover-foreground rounded-xl shadow-popover font-sans text-sm px-4 py-3 flex items-start gap-2.5",
          description: "text-muted-foreground text-xs leading-relaxed",
          actionButton:
            "bg-primary text-primary-foreground rounded-lg px-2.5 py-1 text-xs font-medium",
          cancelButton:
            "bg-secondary text-secondary-foreground rounded-lg px-2.5 py-1 text-xs font-medium",
        },
      }}
      {...props}
    />
  );
}

export { Toaster };
