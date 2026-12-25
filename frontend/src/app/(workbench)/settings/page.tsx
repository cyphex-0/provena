import { Suspense } from "react";

import { ProviderSettings } from "@/components/settings/provider-settings";
import { Skeleton } from "@/components/ui/skeleton";

function SettingsPageFallback() {
  return (
    <div
      className="mx-auto w-full max-w-6xl space-y-8 px-4 py-6 sm:px-6 lg:py-8"
      aria-busy="true"
      aria-label="Loading provider settings"
    >
      <div className="space-y-2">
        <Skeleton className="h-7 w-52" />
        <Skeleton className="h-4 w-96 max-w-full" />
      </div>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        <Skeleton className="h-64 w-full rounded-xl" />
        <Skeleton className="h-64 w-full rounded-xl" />
        <Skeleton className="h-64 w-full rounded-xl" />
      </div>
      <Skeleton className="h-80 w-full rounded-xl" />
    </div>
  );
}

export default function SettingsPage() {
  return (
    <Suspense fallback={<SettingsPageFallback />}>
      <ProviderSettings />
    </Suspense>
  );
}
