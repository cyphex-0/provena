import * as React from "react";

import { cn } from "@/lib/utils";

function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        "bg-card text-foreground border-input placeholder:text-muted-foreground selection:bg-accent selection:text-accent-foreground flex field-sizing-content min-h-20 w-full rounded-lg border px-3 py-2 text-sm leading-relaxed transition-[color,border-color,box-shadow] duration-150 ease-[var(--ease-out-expo)] outline-none",
        "focus-visible:border-ring focus-visible:ring-ring/30 focus-visible:ring-3",
        "aria-invalid:border-status-unresolved-solid aria-invalid:ring-status-unresolved-solid/25 aria-invalid:ring-3",
        "disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

export { Textarea };
