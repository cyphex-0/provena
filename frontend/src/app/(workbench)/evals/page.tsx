import { Suspense } from "react";

import { EvalsDashboard } from "@/components/evals/evals-dashboard";
import { Skeleton } from "@/components/ui/skeleton";

function EvalsPageFallback() {
  return (
    <div className="mx-auto w-full max-w-[1440px] space-y-5 px-4 py-6 sm:px-6">
      <div className="space-y-2">
        <Skeleton className="h-7 w-44" />
        <Skeleton className="h-4 w-96 max-w-full" />
      </div>
      <Skeleton className="h-20 w-full rounded-xl" />
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {Array.from({ length: 5 }).map((_, idx) => (
          <Skeleton key={idx} className="h-28 w-full rounded-xl" />
        ))}
      </div>
      <Skeleton className="h-64 w-full rounded-xl" />
    </div>
  );
}

export default function EvalsPage() {
  return (
    <Suspense fallback={<EvalsPageFallback />}>
      <EvalsDashboard />
    </Suspense>
  );
}
