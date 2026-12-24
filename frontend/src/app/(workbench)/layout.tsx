import { Suspense, type ReactNode } from "react";

import { WorkbenchShell } from "@/components/layout/workbench-shell";
import { Skeleton } from "@/components/ui/skeleton";

function WorkbenchShellFallback() {
  return (
    <div className="bg-background flex h-dvh w-full overflow-hidden">
      <div className="border-surface-rail-border bg-surface-rail hidden h-full w-64 shrink-0 border-r p-3 lg:block">
        <Skeleton className="bg-surface-rail-accent/80 h-8 w-28" />
        <Skeleton className="bg-surface-rail-accent/70 mt-4 h-13 w-full" />
        <div className="mt-5 space-y-2">
          <Skeleton className="bg-surface-rail-accent/60 h-9 w-full" />
          <Skeleton className="bg-surface-rail-accent/60 h-9 w-full" />
          <Skeleton className="bg-surface-rail-accent/60 h-9 w-full" />
          <Skeleton className="bg-surface-rail-accent/60 h-9 w-full" />
        </div>
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="border-border bg-card flex h-13 items-center border-b px-4">
          <Skeleton className="h-5 w-36" />
        </div>
        <div className="flex-1 p-6">
          <Skeleton className="h-8 w-56" />
          <Skeleton className="mt-3 h-4 w-80" />
        </div>
      </div>
    </div>
  );
}

export default function WorkbenchLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return (
    <Suspense fallback={<WorkbenchShellFallback />}>
      <WorkbenchShell>{children}</WorkbenchShell>
    </Suspense>
  );
}
