import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { Slot } from "radix-ui";

import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex w-fit shrink-0 items-center justify-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap transition-colors duration-150 ease-[var(--ease-out-expo)] focus-visible:ring-ring/35 focus-visible:ring-3 [&>svg]:pointer-events-none [&>svg]:size-3",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground border-transparent",
        secondary: "bg-secondary text-secondary-foreground border-transparent",
        outline: "border-border text-foreground bg-transparent",
        high: "bg-status-high-bg border-status-high-border text-status-high-fg",
        medium: "bg-status-medium-bg border-status-medium-border text-status-medium-fg",
        notFound: "bg-status-not-found-bg border-status-not-found-border text-status-not-found-fg",
        conflict: "bg-status-conflict-bg border-status-conflict-border text-status-conflict-fg",
        unresolved:
          "bg-status-unresolved-bg border-status-unresolved-border text-status-unresolved-fg",
        crossChecked:
          "bg-status-crosscheck-bg border-status-crosscheck-border text-status-crosscheck-fg",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

type BadgeProps = React.ComponentProps<"span"> &
  VariantProps<typeof badgeVariants> & {
    asChild?: boolean;
  };

function Badge({ className, variant, asChild = false, ...props }: BadgeProps) {
  const Comp = asChild ? Slot.Root : "span";

  return (
    <Comp data-slot="badge" className={cn(badgeVariants({ variant }), className)} {...props} />
  );
}

export { Badge, badgeVariants };
