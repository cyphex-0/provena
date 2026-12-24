import * as React from "react";

import { cn } from "@/lib/utils";

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        "bg-card text-foreground border-input placeholder:text-muted-foreground selection:bg-accent selection:text-accent-foreground flex h-9 w-full min-w-0 rounded-lg border px-3 py-1 text-sm transition-[color,border-color,box-shadow] duration-150 ease-[var(--ease-out-expo)] outline-none",
        "file:text-foreground file:inline-flex file:h-7 file:border-0 file:bg-transparent file:text-sm file:font-medium",
        "focus-visible:border-ring focus-visible:ring-ring/30 focus-visible:ring-3",
        "aria-invalid:border-status-unresolved-solid aria-invalid:ring-status-unresolved-solid/25 aria-invalid:ring-3",
        "disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

export { Input };
